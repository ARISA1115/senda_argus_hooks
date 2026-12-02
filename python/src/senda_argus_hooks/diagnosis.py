"""検査基盤 (脆弱性診断やバイナリー解析を AI が計画して実行するもの) が、診断の経過を Argus へ出力する API。

受け取り側が、登録した範囲の外への実行と、承認の記録に合わない実行を判定するために必要な項目を、
既存の事象の種類に載せて出力する。専用の事象の種類は作らない。

- 診断の開始: ``agent.run.started``。登録した対象のホスト名の列、範囲のダイジェスト、承認方式を載せる。
  ``start`` は、送信の完了まで待つ。後続の事象より先に、受け取り側へ届いている必要がある
- 判断: ``agent.decision``。段の整数、選んだツール、候補、理由
- ツールの実行: ``tool_call.requested`` と ``tool_call.completed`` と ``tool_call.failed``。宛先のホスト名、
  範囲のダイジェスト、承認の記録を、実行の事象に載せる
- 指摘: ``agent.step.completed``。種類、重要度、確信度、根拠の事象の識別子とハッシュ。本文は載せない
- 診断の終了: ``agent.run.completed`` か ``agent.run.failed``

載せない値: ツールの結果の本文、見つかった資格情報の値、引数の本文、承認した人の氏名とメール。
結果はハッシュと走査用の文だけを載せる。走査用の文は、Argus が保存しない。

診断の識別子は run_id として全ての事象に付く。LLM を呼ぶ処理と MCP を呼ぶ処理が別のプロセスのときは、
環境変数 ``SENDA_ARGUS_RUN_ID`` に同じ識別子を設定して起動する (register が読む)。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import urllib.parse
from collections.abc import Iterable, Sequence
from typing import Any, Final

from senda_argus_hooks.core.context import reset_run_id, set_run_id
from senda_argus_hooks.core.hashing import sha256_value
from senda_argus_hooks.core.identity import derive_tool_purpose_id
from senda_argus_hooks.core.result_scan import redact_scan_string, result_scan_fields
from senda_argus_hooks.core.runtime import emit_event, get_bus, get_config

logger = logging.getLogger("senda_argus_hooks.diagnosis")

APPROVAL_MODES: Final[frozenset[str]] = frozenset({"human", "auto", "external_agent"})
PRINCIPAL_TYPES: Final[frozenset[str]] = frozenset({"human", "auto_policy", "external_agent"})
DECISIONS: Final[frozenset[str]] = frozenset({"approved", "denied"})
SEVERITIES: Final[frozenset[str]] = frozenset({"info", "low", "medium", "high", "critical"})
MAX_REASON_CHARS: Final[int] = 500
MAX_HOSTS: Final[int] = 32
MAX_ID_CHARS: Final[int] = 128
MAX_EVIDENCE: Final[int] = 16
TOOL_TYPE: Final[str] = "diagnosis_worker"

_HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9._-]{0,251}[a-z0-9])?$")


def normalize_host(value: Any) -> str | None:
    """宛先を、小文字のホスト名だけにする。利用者の情報、ポート、パス、末尾の点、角括弧を除く。

    読めない値は None を返す。IP アドレスもそのまま文字列で返す。
    """
    if not isinstance(value, str) or not value.strip():
        return None
    raw = value.strip()
    try:
        parsed = urllib.parse.urlsplit(raw if "://" in raw else f"//{raw}")
        host = parsed.hostname
    except ValueError:
        return None
    if not host:
        return None
    host = host.lower().rstrip(".")
    if ":" in host:  # IPv6
        return host
    return host if _HOST_RE.match(host) else None


def normalize_scope_entry(value: Any) -> str | None:
    """登録した対象の 1 項目を正規化する。`*.example.com` は、そのドメインとサブドメインを表す。

    ワイルドカードは先頭の `*.` だけを認める。それ以外の位置の `*` は、読めない項目として None を返す。
    """
    if isinstance(value, str) and value.strip().startswith("*."):
        host = normalize_host(value.strip()[2:])
        return f"*.{host}" if host else None
    return normalize_host(value)


def normalize_scope(values: Iterable[Any]) -> tuple[list[str], bool]:
    """登録した対象の並びを、正規化し、重複を除き、並べて返す。上限を超えたときは、超えたマークを真にする。"""
    found = sorted({h for h in (normalize_scope_entry(v) for v in values) if h})
    return found[:MAX_HOSTS], len(found) > MAX_HOSTS


def normalize_hosts(values: Iterable[Any]) -> tuple[list[str], bool]:
    """ホスト名の列を、正規化し、重複を除き、並べて返す。上限を超えたときは、超えたマークを真にする。"""
    found = sorted({h for h in (normalize_host(v) for v in values) if h})
    return found[:MAX_HOSTS], len(found) > MAX_HOSTS


def scope_digest(hosts: Iterable[Any]) -> str:
    """登録した対象のホスト名の列のダイジェスト。順序と綴りの違いを吸収した値から作る。"""
    found = sorted({h for h in (normalize_scope_entry(v) for v in hosts) if h})
    return "sha256:" + hashlib.sha256(json.dumps(found, ensure_ascii=False).encode("utf-8")).hexdigest()


def _clip(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    text = str(value)
    return text[:limit]


def _safe_id(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > MAX_ID_CHARS or any(ord(c) < 0x20 or ord(c) == 0x7F for c in text):
        return None
    return text


class Approval:
    """承認の記録。承認した人の氏名とメールは持たない。主体の種類と記録の識別子だけを載せる。"""

    def __init__(
        self,
        *,
        mode: str,
        principal_type: str,
        decision: str,
        decided_at: str,
        record_id: str | None = None,
        response_hash: str | None = None,
    ) -> None:
        if mode not in APPROVAL_MODES:
            raise ValueError(f"mode must be one of {sorted(APPROVAL_MODES)}")
        if principal_type not in PRINCIPAL_TYPES:
            raise ValueError(f"principal_type must be one of {sorted(PRINCIPAL_TYPES)}")
        if decision not in DECISIONS:
            raise ValueError(f"decision must be one of {sorted(DECISIONS)}")
        self.mode = mode
        self.principal_type = principal_type
        self.decision = decision
        self.decided_at = decided_at
        self.record_id = _safe_id(record_id)
        self.response_hash = response_hash if isinstance(response_hash, str) and response_hash.startswith("sha256:") else None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "mode": self.mode,
            "principal_type": self.principal_type,
            "decision": self.decision,
            "decided_at": self.decided_at,
        }
        if self.record_id:
            out["record_id"] = self.record_id
        if self.response_hash:
            out["response_hash"] = self.response_hash
        return out


class Diagnosis:
    """1 回の診断。``diagnosis_id`` が run_id になる。"""

    def __init__(
        self,
        diagnosis_id: str,
        *,
        kind: str,
        approval_mode: str,
        scope_hosts: Sequence[Any] = (),
        mode: str = "standard",
        resend: bool = False,
        original_started_at: str | None = None,
        agent_id: str | None = None,
        wait_seconds: float = 10.0,
    ) -> None:
        run_id = _safe_id(diagnosis_id)
        if run_id is None:
            raise ValueError("diagnosis_id must be a non-empty printable string of at most 128 characters")
        if approval_mode not in APPROVAL_MODES:
            raise ValueError(f"approval_mode must be one of {sorted(APPROVAL_MODES)}")
        self.run_id = run_id
        self.kind = _clip(kind, 64) or "unknown"
        self.mode = _clip(mode, 32) or "standard"
        self.approval_mode = approval_mode
        self.scope_hosts, self.scope_truncated = normalize_scope(scope_hosts)
        self.scope_digest = scope_digest(scope_hosts)
        self.resend = bool(resend)
        self.original_started_at = _clip(original_started_at, 64)
        self.agent_id = agent_id
        self.wait_seconds = wait_seconds
        self._step = 0

    # ----- 共通 -----
    def _emit(self, event_type: str, **kwargs: Any) -> dict[str, Any]:
        token = set_run_id(self.run_id)
        try:
            return emit_event(event_type, agent_id=self.agent_id, **kwargs)
        finally:
            reset_run_id(token)

    # ----- 診断の開始と終了 -----
    def start(self) -> bool:
        """診断の開始の事象を出力し、送信の完了まで待つ。受け取り側が 2xx を返したなら True を返す。

        True でないとき、後続の事象は、受け取り側で範囲を読めない呼び出しとして判定される。
        """
        block: dict[str, Any] = {
            "kind": self.kind,
            "mode": self.mode,
            "approval_mode": self.approval_mode,
            "scope_hosts": self.scope_hosts,
            "scope_digest": self.scope_digest,
            "resend": self.resend,
        }
        if self.scope_truncated:
            block["scope_truncated"] = True
        if self.original_started_at:
            block["original_started_at"] = self.original_started_at
        self._emit(
            "agent.run.started",
            source={"component": "diagnosis", "sdk": "senda_argus_hooks", "operation": "start"},
            data={"diagnosis": block},
            status="start",
        )
        bus = get_bus()
        bus.flush()
        ok = True
        for exporter in bus.exporters:
            wait = getattr(exporter, "wait_drained", None)
            if callable(wait):
                ok = bool(wait(self.wait_seconds)) and ok
        if not ok:
            logger.warning("the diagnosis start event was not confirmed by the receiver (run_id=%s)", self.run_id)
        return ok

    def complete(self, outcome: str = "completed") -> None:
        self._emit(
            "agent.run.completed",
            source={"component": "diagnosis", "sdk": "senda_argus_hooks", "operation": "complete"},
            data={"diagnosis": {"outcome": _clip(outcome, 64)}},
            status="success",
        )

    def fail(self, reason: str = "failed") -> None:
        self._emit(
            "agent.run.failed",
            source={"component": "diagnosis", "sdk": "senda_argus_hooks", "operation": "fail"},
            data={"diagnosis": {"outcome": _clip(reason, 64)}},
            status="error",
            error={"type": "diagnosis_failed", "message": _clip(reason, 200)},
        )

    # ----- 判断 -----
    def decision(
        self,
        selected_tool: str,
        *,
        alternatives: Sequence[str] = (),
        reason: str | None = None,
        step: int | None = None,
    ) -> int:
        """ツールの選択を出力し、段の整数を返す。step を省くと 1 から順に付ける。"""
        self._step = step if isinstance(step, int) and step >= 1 else self._step + 1
        data: dict[str, Any] = {
            "step": self._step,
            "selected_tool": _clip(selected_tool, 128),
            "alternatives": [str(a)[:128] for a in list(alternatives)[:MAX_HOSTS]],
        }
        if reason:
            # 理由は LLM の自由な文で、見つけた資格情報の値を含みうる。名前つきの値と既知の形式を、載せる前に伏せる。
            data["reason"] = _clip(redact_scan_string(str(reason)), MAX_REASON_CHARS)
        self._emit(
            "agent.decision",
            source={"component": "diagnosis", "sdk": "senda_argus_hooks", "operation": "decision"},
            data=data,
            status="success",
        )
        return self._step

    # ----- ツールの実行 -----
    def tool_requested(
        self,
        tool_name: str,
        *,
        destinations: Sequence[Any] = (),
        arguments: Any = None,
        approval: Approval | None = None,
        scope_hosts: Sequence[Any] | None = None,
    ) -> dict[str, Any]:
        """ツールの実行の開始を出力する。引数の本文は載せず、ハッシュと宛先のホスト名だけを載せる。

        ``scope_hosts`` を渡すと、その呼び出しが見ている範囲のダイジェストを載せる。受け取り側は、
        診断の開始で確定した範囲のダイジェストと比べ、違えば範囲の変更として判定する。
        """
        hosts, truncated = normalize_hosts(destinations)
        tool: dict[str, Any] = {
            "framework": "diagnosis",
            "tool_name": _clip(tool_name, 128),
            "tool_type": TOOL_TYPE,
            "purpose_id": derive_tool_purpose_id(framework="diagnosis", tool_name=str(tool_name), tool_type=TOOL_TYPE),
            "arguments_hash": sha256_value(arguments),
            "destination_hosts": hosts,
            # 範囲を渡さない呼び出しは、診断の開始で出したダイジェストをそのまま使う。登録した対象が上限で切れていても、
            # 切った後の並びから作り直すと、開始のものと食い違い、全ての呼び出しが範囲の変更になる。
            "scope_digest": scope_digest(scope_hosts) if scope_hosts is not None else self.scope_digest,
        }
        if truncated:
            tool["destination_hosts_truncated"] = True
        if approval is not None:
            tool["approval"] = approval.to_dict()
        return self._emit(
            "tool_call.requested",
            source={"component": "diagnosis", "sdk": "senda_argus_hooks", "operation": "tool_requested"},
            data={"tool": tool},
            status="start",
            purpose_id=tool["purpose_id"],
        )

    def tool_completed(self, tool_name: str, result: Any = None, *, status: str = "success") -> dict[str, Any]:
        """ツールの実行の終了を出力する。結果の本文は載せず、ハッシュと走査用の文だけを載せる。"""
        tool: dict[str, Any] = {
            "framework": "diagnosis",
            "tool_name": _clip(tool_name, 128),
            "tool_type": TOOL_TYPE,
            "purpose_id": derive_tool_purpose_id(framework="diagnosis", tool_name=str(tool_name), tool_type=TOOL_TYPE),
            "result_hash": sha256_value(result),
            "status": _clip(status, 32),
        }
        if get_config().scan_result:
            tool.update(result_scan_fields(result))
        return self._emit(
            "tool_call.completed",
            source={"component": "diagnosis", "sdk": "senda_argus_hooks", "operation": "tool_completed"},
            data={"tool": tool},
            status="success",
            purpose_id=tool["purpose_id"],
        )

    def tool_failed(self, tool_name: str, error_type: str = "error") -> dict[str, Any]:
        tool = {
            "framework": "diagnosis",
            "tool_name": _clip(tool_name, 128),
            "tool_type": TOOL_TYPE,
            "purpose_id": derive_tool_purpose_id(framework="diagnosis", tool_name=str(tool_name), tool_type=TOOL_TYPE),
        }
        return self._emit(
            "tool_call.failed",
            source={"component": "diagnosis", "sdk": "senda_argus_hooks", "operation": "tool_failed"},
            data={"tool": tool},
            status="error",
            error={"type": _clip(error_type, 64)},
            purpose_id=tool["purpose_id"],
        )

    # ----- 指摘 -----
    def finding(
        self,
        kind: str,
        severity: str,
        confidence: float,
        *,
        evidence: Sequence[dict[str, str]] = (),
        service: str | None = None,
    ) -> dict[str, Any]:
        """指摘を出力する。本文は載せない。根拠は、事象の識別子とハッシュだけを載せる。"""
        if severity not in SEVERITIES:
            raise ValueError(f"severity must be one of {sorted(SEVERITIES)}")
        refs = []
        for item in list(evidence)[:MAX_EVIDENCE]:
            event_id = _safe_id(item.get("event_id"))
            digest = item.get("hash")
            ref: dict[str, str] = {}
            if event_id:
                ref["event_id"] = event_id
            if isinstance(digest, str) and digest.startswith("sha256:"):
                ref["hash"] = digest
            if ref:
                refs.append(ref)
        block: dict[str, Any] = {
            "kind": _clip(kind, 64),
            "severity": severity,
            "confidence": max(0.0, min(1.0, float(confidence))),
            "evidence": refs,
        }
        if service:
            block["service"] = _clip(service, 64)
        return self._emit(
            "agent.step.completed",
            source={"component": "diagnosis", "sdk": "senda_argus_hooks", "operation": "finding"},
            data={"finding": block},
            status="success",
        )
