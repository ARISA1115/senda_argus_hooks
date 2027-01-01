"""フック SDK の事象の JSONL を読み、Argus の取り込みへ送る。

変換はしない。入力の行は、フック SDK が書いた事象そのものとして、そのまま送る。event_id も入力の値のまま
送るため、同じ行を二度送っても、受け取り側が重複を除く。

順序:

- 1 つの run_id の ``agent.run.started`` は、同じ送信の中の他の全ての事象より先に送る。受け取り側は、
  診断の開始の事象を取り込みの時点で読むため、先に届かないと、後の事象が判別できなかった呼び出しになる
- 入力が複数のファイルでも、読み取りの 1 回ごとに、時刻の順へ並べてから送る

位置:

- 位置は、ファイルごとのバイト位置で、状態のファイルへ保存する。位置は、送り先が 2xx を返した行
  (と、隔離した行) の最初からの連続した範囲までだけ進める。送り先が止まって再開しても、欠落も重複も出ない
- ファイルが位置より小さくなったとき (置き換えられた) は、最初から読み直す。受け取り側が event_id で
  重複を除く

失敗:

- 400 で拒否されたバッチは、半分に分けて送り直し、拒否される 1 行を特定して隔離のファイルへ移す。位置は進める
- 400 以外の失敗 (接続の失敗、5xx) は、位置を進めずに止める。次の周期で同じ範囲から送り直す
- 壊れた行 (JSON でない、オブジェクトでない、1 行が上限を超える) は、読み取りの時点で隔離する
- run_id が空でない文字列でない行は、読み取りの時点で隔離する。受け取り側は、その行を保存せずに 2xx を返す

秘匿:

- 資格情報は、呼び出し側が環境変数から読んで ``send`` へ渡す。この module は資格情報を記録にも標準出力にも出さない
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Final

logger = logging.getLogger("senda_argus_hooks.collectors.jsonl_sender")

# 1 回の送信に入れる件数の既定値。受け取り側は、応答の前に事象を 1 件ずつ評価する。件数が多いと
# 応答が送信の待ち時間を超え、受け取り側が保存を終えていても、送信は失敗として終わる。
BATCH_SIZE: Final[int] = 50
# 送信 1 回の応答を待つ秒数の既定値。フックが 1 件を送るときの 10 秒は、複数の事象を 1 回で送る評価には短い。
SEND_TIMEOUT_SECONDS: Final[int] = 60
# 位置までの先頭の fingerprint に使うバイト数。置き換えられたファイルを見分ける。
HEAD_BYTES: Final[int] = 256
# 読み取りの前に、全入力から先に拾って送る診断の開始の事象の上限。
MAX_PRESEND_STARTS: Final[int] = 10_000
MAX_LINE_BYTES: Final[int] = 1_000_000
# 読み取り 1 回で持つ件数の上限。順序の入れ替えと位置の計算を、メモリに載る範囲で行う。
MAX_EVENTS_PER_ROUND: Final[int] = 5_000
MAX_QUARANTINE_BYTES: Final[int] = 10_000_000
# 受け取り側が検知の時刻を丸める境目。生成から送るまでがこれを超えると、検知の時刻が丸められる。
LATE_SECONDS: Final[int] = 300
RUN_START: Final[str] = "agent.run.started"
RUN_END_TYPES: Final[frozenset[str]] = frozenset({"agent.run.started", "agent.run.completed", "agent.run.failed"})
# 受け取り側が 1 件ごとに 1 Action と数える事象の種類のうち、診断の開始と終了を除く。dry-run の見込みに使う。
STATUS_REJECTED: Final[frozenset[int]] = frozenset({400, 413, 422})


class MixedTenantError(ValueError):
    """入力に、別の組織を指す記録が混ざっている。1 つの送信は 1 つの組織の鍵に対応する。"""


@dataclass
class _Line:
    path: str
    end: int
    event: dict[str, Any] | None
    done: bool = False


@dataclass
class SendResult:
    read: int = 0
    sent: int = 0
    quarantined: int = 0
    failed: int = 0
    late: int = 0
    by_type: dict[str, int] = field(default_factory=dict)
    actions_estimate: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "read": self.read,
            "sent": self.sent,
            "quarantined": self.quarantined,
            "failed": self.failed,
            "late_over_300s": self.late,
            "by_type": dict(self.by_type),
            "actions_estimate": self.actions_estimate,
        }


INGEST_PATH: Final[str] = "/v1/agent-runs/ingest"


def send_timeout_seconds(raw: str | None) -> int:
    """送信 1 回の応答を待つ秒数。環境変数が空なら既定値を返し、1 より小さい数は 1 にする。"""
    text = (raw or "").strip()
    if not text:
        return SEND_TIMEOUT_SECONDS
    return max(1, int(text))


def normalize_endpoint(value: str) -> str:
    """送り先の URL を、取り込みの経路を含まない基底の URL にする。

    取り込みの経路を含む URL を渡しても、経路が二重にならないようにする。二重になると、全ての送信が失敗する。
    """
    text = value.strip().rstrip("/")
    return text.removesuffix(INGEST_PATH).rstrip("/")


def _has_run_id(event: dict[str, Any]) -> bool:
    """受け取り側が保存する事象かどうか。run_id が空でない文字列のときだけ保存される。"""
    run_id = event.get("run_id")
    return isinstance(run_id, str) and bool(run_id)


def _parse_time(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


class JsonlSender:
    """JSONL のファイルかディレクトリを、位置を保ちながら送る。

    ``send`` は、事象の一覧を送り、2xx のとき True を返す。``last_status`` は、直前の送信の HTTP の符号
    (接続の失敗は None) を返す。400 の拒否だけを、隔離の対象にする。
    """

    def __init__(
        self,
        send: Callable[[list[dict[str, Any]]], bool],
        last_status: Callable[[], int | None],
        *,
        state_path: str | Path,
        quarantine_path: str | Path,
        batch_size: int = BATCH_SIZE,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._send = send
        self._last_status = last_status
        self._state_path = Path(state_path)
        self._quarantine_path = Path(quarantine_path)
        self._batch_size = max(1, int(batch_size))
        self._clock = clock
        self._dry = False
        self._tenant: str | None = None
        # ファイルごとの、先頭の数百バイトの fingerprint。置き換えられたファイルを、大きさでなく中身で見分ける。
        self._heads: dict[str, tuple[int, str]] = {}
        self._pre_sent: set[str] = set()
        self._offsets: dict[str, int] = self._load_state()

    # ----- 状態 -----
    def _load_state(self) -> dict[str, int]:
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        offsets = raw.get("offsets") if isinstance(raw, dict) else None
        tenant = raw.get("tenant_id") if isinstance(raw, dict) else None
        self._tenant = tenant if isinstance(tenant, str) and tenant else None
        heads = raw.get("heads") if isinstance(raw, dict) else None
        if isinstance(heads, dict):
            for key, item in heads.items():
                if (
                    isinstance(item, list)
                    and len(item) == 2
                    and isinstance(item[0], int)
                    and isinstance(item[1], str)
                ):
                    self._heads[str(key)] = (item[0], item[1])
        if not isinstance(offsets, dict):
            return {}
        return {str(k): int(v) for k, v in offsets.items() if isinstance(v, int) and v >= 0}

    def _save_state(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._state_path.with_suffix(self._state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(
                {
                    "offsets": self._offsets,
                    "heads": {k: list(v) for k, v in self._heads.items()},
                    "tenant_id": self._tenant,
                },
                ensure_ascii=False,
            ), encoding="utf-8")
        os.replace(tmp, self._state_path)

    # ----- 隔離 -----
    def _quarantine(self, raw: bytes | str, reason: str) -> None:
        if self._dry:
            return
        self._quarantine_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            size = self._quarantine_path.stat().st_size
        except OSError:
            size = 0
        if size >= MAX_QUARANTINE_BYTES:
            logger.warning("quarantine file is full; the rejected line is dropped (reason=%s)", reason)
            return
        text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
        # 隔離のファイルへ入れる行は、1 行が上限の 1 MB を超えないよう切る。
        record = {"reason": reason, "line": text[:MAX_LINE_BYTES]}
        with self._quarantine_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    # ----- 読み取り -----
    @staticmethod
    def expand(inputs: Iterable[str | Path]) -> list[Path]:
        files: list[Path] = []
        for item in inputs:
            path = Path(item)
            if path.is_dir():
                files.extend(sorted(p for p in path.rglob("*.jsonl") if p.is_file()))
            elif path.is_file():
                files.append(path)
        seen: set[Path] = set()
        unique: list[Path] = []
        for path in files:
            real = path.resolve()
            if real not in seen:
                seen.add(real)
                unique.append(real)
        return unique

    @staticmethod
    def _head_digest(path: Path, length: int) -> str | None:
        """ファイルの先頭 length バイトの fingerprint。読めない、または短いときは None を返す。"""
        try:
            with path.open("rb") as handle:
                data = handle.read(length)
        except OSError:
            return None
        if len(data) < length:
            return None
        return hashlib.sha256(data).hexdigest()

    def _resume_offset(self, path: Path, key: str, size: int) -> int:
        """保存した位置を、同じファイルのときだけ採る。置き換えられたファイルは、最初から読む。

        大きさだけでは、同じ大きさか、より大きい置き換えを見分けられない。位置までの先頭の fingerprint が違えば、
        別のファイルとして、最初から読み直す。受け取り側が event_id で重複を除く。
        """
        offset = self._offsets.get(key, 0)
        if offset <= 0:
            return 0
        if offset > size:
            return 0
        saved = self._heads.get(key)
        if saved is not None and self._head_digest(path, saved[0]) != saved[1]:
            return 0
        return offset

    def _remember_head(self, key: str, offset: int) -> None:
        if offset <= 0:
            self._heads.pop(key, None)
            return
        length = min(HEAD_BYTES, offset)
        digest = self._head_digest(Path(key), length)
        if digest is not None:
            self._heads[key] = (length, digest)

    def _read_round(self, files: list[Path], result: SendResult) -> list[_Line]:
        lines: list[_Line] = []
        for path in files:
            if len(lines) >= MAX_EVENTS_PER_ROUND:
                break
            key = str(path)
            try:
                size = path.stat().st_size
            except OSError:
                continue
            offset = self._resume_offset(path, key, size)
            if offset != self._offsets.get(key, 0):
                self._offsets[key] = offset  # 置き換えられたファイル。最初から読み直す。
                self._remember_head(key, offset)
            with path.open("rb") as handle:
                handle.seek(offset)
                position = offset
                while len(lines) < MAX_EVENTS_PER_ROUND:
                    chunk = handle.readline(MAX_LINE_BYTES + 1)
                    if not chunk:
                        break
                    if not chunk.endswith(b"\n") and len(chunk) <= MAX_LINE_BYTES:
                        break  # 書き込み途中の最終行は、次の周期で読む
                    if len(chunk) > MAX_LINE_BYTES:
                        # 上限を超える 1 行は、改行まで読み捨てて隔離する。
                        position += len(chunk)
                        while not chunk.endswith(b"\n"):
                            chunk = handle.readline(MAX_LINE_BYTES + 1)
                            if not chunk:
                                break
                            position += len(chunk)
                        self._quarantine("(line over the size limit)", "line_too_long")
                        result.quarantined += 1
                        lines.append(_Line(key, position, None, True))
                        continue
                    position += len(chunk)
                    text = chunk.strip()
                    if not text:
                        lines.append(_Line(key, position, None, True))
                        continue
                    try:
                        event = json.loads(text)
                    except ValueError:
                        event = None
                    if not isinstance(event, dict):
                        self._quarantine(text, "not_a_json_object")
                        result.quarantined += 1
                        lines.append(_Line(key, position, None, True))
                        continue
                    if not _has_run_id(event):
                        # 受け取り側は、run_id の無い事象を保存せずに 2xx を返す。送信済みとして数えると、
                        # 保存されなかったことが出力に現れない。
                        self._quarantine(text, "no_run_id")
                        result.quarantined += 1
                        lines.append(_Line(key, position, None, True))
                        continue
                    done = str(event.get("event_id") or "") in self._pre_sent
                    lines.append(_Line(key, position, event, done))
        return lines

    # ----- 送信 -----
    def _send_with_split(self, group: list[_Line], result: SendResult) -> bool:
        """group を送る。400 は半分に分け、1 行まで絞って隔離する。False は、止める失敗。"""
        events = [line.event for line in group if line.event is not None]
        if not events:
            return True
        if self._send(events):
            for line in group:
                line.done = True
            result.sent += len(events)
            return True
        status = self._last_status()
        if status not in STATUS_REJECTED:
            result.failed += len(events)
            return False
        if len(group) == 1:
            self._quarantine(json.dumps(group[0].event, ensure_ascii=False), f"rejected_status_{status}")
            group[0].done = True
            result.quarantined += 1
            return True
        middle = len(group) // 2
        # 前半が止める失敗なら、後半は送らない。順序の保証が崩れるため。
        if not self._send_with_split(group[:middle], result):
            return False
        return self._send_with_split(group[middle:], result)

    @staticmethod
    def _ordered(lines: list[_Line]) -> list[_Line]:
        """run_id ごとに診断の開始を先頭へ置き、残りは時刻の順に並べる。"""
        pending = [line for line in lines if line.event is not None and not line.done]
        pending.sort(key=lambda line: (_parse_time(line.event.get("timestamp")) or 0.0))
        started = [line for line in pending if line.event.get("event_type") == RUN_START]
        others = [line for line in pending if line.event.get("event_type") != RUN_START]
        return started + others

    def _advance(self, lines: list[_Line]) -> None:
        by_file: dict[str, list[_Line]] = {}
        for line in lines:
            by_file.setdefault(line.path, []).append(line)
        for path, items in by_file.items():
            end = self._offsets.get(path, 0)
            for item in items:  # 読んだ順 (ファイルの先頭から)
                if not item.done:
                    break
                end = item.end
            self._offsets[path] = end
            self._remember_head(path, end)

    def _check_tenants(self, lines: list[_Line]) -> None:
        """記録が組織の識別子を持つとき、1 つの送信の中で 1 種類でなければ拒否する。

        送り先の組織は鍵で決まる。別の組織を指す記録が混ざると、片方の組織の画面へ他方の記録が入る。
        """
        seen = {
            str(line.event.get("tenant_id"))
            for line in lines
            if line.event is not None and isinstance(line.event.get("tenant_id"), str) and line.event.get("tenant_id")
        }
        if self._tenant:
            seen.add(self._tenant)
        if len(seen) > 1:
            raise MixedTenantError(f"input has records for {len(seen)} different organizations; refusing to send")
        if seen and not self._dry:
            self._tenant = next(iter(seen))

    def _scan_starts(self, files: list[Path]) -> list[_Line]:
        """全入力の未送信の範囲から、診断の開始の事象だけを先に拾う。

        読み取りの 1 回は件数の上限で区切る。開始の事象が上限より後ろにあると、その run の呼び出しが、
        範囲を知らせる事象より先に届く。開始の事象は少ないため、全入力を走査して先に送る。
        """
        found: list[_Line] = []
        seen: set[str] = set()
        for path in files:
            key = str(path)
            try:
                size = path.stat().st_size
            except OSError:
                continue
            offset = self._resume_offset(path, key, size)
            with path.open("rb") as handle:
                handle.seek(offset)
                while len(found) < MAX_PRESEND_STARTS:
                    chunk = handle.readline(MAX_LINE_BYTES + 1)
                    if not chunk:
                        break
                    if not chunk.endswith(b"\n") or len(chunk) > MAX_LINE_BYTES:
                        continue
                    if b"agent.run.started" not in chunk:
                        continue
                    try:
                        event = json.loads(chunk)
                    except ValueError:
                        continue
                    if not isinstance(event, dict) or event.get("event_type") != RUN_START:
                        continue
                    if not _has_run_id(event):
                        continue  # 読み取りの時点で隔離する
                    event_id = str(event.get("event_id") or "")
                    if event_id and event_id in seen:
                        continue
                    seen.add(event_id)
                    found.append(_Line("", 0, event))
        return found

    def _presend_starts(self, files: list[Path], result: SendResult) -> bool:
        """診断の開始の事象を、他の全ての事象より先に送る。止める失敗のときは False を返す。"""
        starts = self._scan_starts(files)
        if not starts:
            return True
        self._check_tenants(starts)
        starts.sort(key=lambda line: _parse_time((line.event or {}).get("timestamp")) or 0.0)
        for begin in range(0, len(starts), self._batch_size):
            group = starts[begin : begin + self._batch_size]
            if not self._send_with_split(group, result):
                return False
            for line in group:
                event_id = str((line.event or {}).get("event_id") or "")
                if line.done and event_id:
                    self._pre_sent.add(event_id)
        return True

    def _count(self, lines: list[_Line], result: SendResult) -> None:
        now = self._clock()
        types: Counter[str] = Counter()
        for line in lines:
            if line.event is None:
                continue
            result.read += 1
            event_type = str(line.event.get("event_type") or "")
            types[event_type] += 1
            stamp = _parse_time(line.event.get("timestamp"))
            if stamp is not None and now - stamp > LATE_SECONDS:
                result.late += 1
        for name, count in types.items():
            result.by_type[name] = result.by_type.get(name, 0) + count
            if name not in RUN_END_TYPES:
                result.actions_estimate += count

    def run_once(self, inputs: Iterable[str | Path], *, dry_run: bool = False) -> SendResult:
        """入力を読み切るまで、読み取りの 1 回ごとに並べて送る。dry_run は何も送らず、位置も進めない。"""
        files = self.expand(inputs)
        result = SendResult()
        if dry_run:
            saved = dict(self._offsets)
            self._dry = True
            try:
                while True:
                    lines = self._read_round(files, result)
                    if not lines:
                        break
                    self._check_tenants(lines)
                    self._count(lines, result)
                    # 位置を進めて続きを読む。dry_run の最後に戻す。
                    for line in lines:
                        line.done = True
                    self._advance(lines)
            finally:
                self._offsets = saved
                self._dry = False
            return result
        self._pre_sent = set()
        if not self._presend_starts(files, result):
            return result
        while True:
            lines = self._read_round(files, result)
            if not lines:
                break
            self._check_tenants(lines)
            self._count(lines, result)
            ordered = self._ordered(lines)
            stopped = False
            for start in range(0, len(ordered), self._batch_size):
                group = ordered[start : start + self._batch_size]
                if not self._send_with_split(group, result):
                    stopped = True
                    break
            self._advance(lines)
            self._save_state()
            if stopped:
                break
        if result.late:
            logger.warning(
                "%d events were generated more than %d seconds before sending; "
                "the receiver rounds their detection time",
                result.late,
                LATE_SECONDS,
            )
        return result
