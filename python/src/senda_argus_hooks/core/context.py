from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4


@dataclass
class RuntimeConfig:
    project: str = "default"
    environment: str = "dev"
    capture_prompt: bool = False
    capture_response: bool = False
    capture_arguments: bool = False
    capture_result: bool = False
    # 戻り値の本文とは別に、検知の走査だけに使う文を送る。本文は保存されるが、この文は Argus が
    # 判定の後に捨てる。既定で送らないと、戻り値に埋め込まれた指示が規則に届かない。
    scan_result: bool = True
    # 呼び出しの引数から、検知の走査だけに使う文を送る。本文の保存は capture_arguments が決める。
    # 既定で送らないと、引数を読む規則に呼び出しの中身が届かず、シェルの命令も資格情報のファイルの名前も
    # 検知できない。秘匿した文でも引数の文字は残るため、送らない導入は無効にする。Argus は判定の後に捨てる。
    scan_arguments: bool = True
    # 推論へ渡った利用者側の入力、すなわち音声のセッションの発話の文字起こしから、検知の走査だけに
    # 使う文を送る。本文の保存は capture_prompt が決める。既定で送らないと、話し言葉に紛れた指示が
    # 規則に届かない。
    scan_input: bool = True
    # ツールの実行の前に Argus の判定を問い合わせ、拒否と承認待ちの呼び出しを止める。既定は無効。
    enforce_precheck: bool = False
    # 文書のアクセス区分として読むメタデータの鍵 (例: department、acl、owner)。顧客が決める。空なら文書ごとの
    # 区分を送らない。値は鍵と値の対のハッシュにして送り、原文は送らない。
    access_label_keys: tuple[str, ...] = ()
    # 判定に接続できないときに通すか。
    precheck_fail_open: bool = True
    capture_hash: bool = True
    redact: bool = True
    actor: dict[str, Any] = field(default_factory=dict)
    tenant_id: str | None = None
    session_id: str | None = None
    conversation_id: str | None = None
    run_id: str | None = None
    turn_id: str | None = None
    agent_id: str | None = None
    purpose_id: str | None = None
    agent_hint: str | None = None
    # 実行環境の札。production と staging と test と evaluation に限る。受け取り側は試験と評価の札が
    # 付いた run からの外部への通信を検知する。設定に無い値は載せない。
    run_environment: str | None = None


def new_run_id() -> str:
    return f"run_{uuid4().hex}"


def new_turn_id() -> str:
    return f"turn_{uuid4().hex}"


_current_trace_id: ContextVar[str | None] = ContextVar("senda_trace_id", default=None)
_current_span_id: ContextVar[str | None] = ContextVar("senda_span_id", default=None)
_current_run_id: ContextVar[str | None] = ContextVar("senda_run_id", default=None)
_current_turn_id: ContextVar[str | None] = ContextVar("senda_turn_id", default=None)
_current_agent_id: ContextVar[str | None] = ContextVar("senda_agent_id", default=None)
_current_purpose_id: ContextVar[str | None] = ContextVar("senda_purpose_id", default=None)


def get_trace_id() -> str | None:
    return _current_trace_id.get()


def set_trace_id(trace_id: str | None):
    return _current_trace_id.set(trace_id)


def reset_trace_id(token) -> None:
    _current_trace_id.reset(token)


def get_parent_span_id() -> str | None:
    return _current_span_id.get()


def set_span_id(span_id: str | None):
    return _current_span_id.set(span_id)


def reset_span_id(token) -> None:
    _current_span_id.reset(token)


def get_run_id() -> str | None:
    return _current_run_id.get()


def set_run_id(run_id: str | None):
    return _current_run_id.set(run_id)


def reset_run_id(token) -> None:
    _current_run_id.reset(token)


def get_turn_id() -> str | None:
    return _current_turn_id.get()


def set_turn_id(turn_id: str | None):
    return _current_turn_id.set(turn_id)


def reset_turn_id(token) -> None:
    _current_turn_id.reset(token)


def get_agent_id() -> str | None:
    return _current_agent_id.get()


def set_agent_id(agent_id: str | None):
    return _current_agent_id.set(agent_id)


def reset_agent_id(token) -> None:
    _current_agent_id.reset(token)


def get_purpose_id() -> str | None:
    return _current_purpose_id.get()


def set_purpose_id(purpose_id: str | None):
    return _current_purpose_id.set(purpose_id)


def reset_purpose_id(token) -> None:
    _current_purpose_id.reset(token)
