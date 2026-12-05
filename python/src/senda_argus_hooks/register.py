from __future__ import annotations

import contextlib
import os
from typing import Any

# Import exporters package to register built-in exporters.
import senda_argus_hooks.exporters  # noqa: F401
from senda_argus_hooks.core.context import RuntimeConfig
from senda_argus_hooks.core.queue import EventBus
from senda_argus_hooks.core.runtime import configure, get_bus
from senda_argus_hooks.exporters.registry import create_exporter
from senda_argus_hooks.instrumentors import (
    AnthropicInstrumentor,
    ArgusSDKInstrumentor,
    BedrockInstrumentor,
    LiteLLMInstrumentor,
    MCPPythonInstrumentor,
    ModelLoadingInstrumentor,
    OllamaInstrumentor,
    OpenAIInstrumentor,
    OpenAIRealtimeInstrumentor,
    VertexAIInstrumentor,
)
from senda_argus_hooks.integrations.openai_agents import OpenAIAgentsInstrumentor

_ACTIVE_INSTRUMENTORS: list[Any] = []
_ACTIVE_RAG_INSTRUMENTATIONS: list[Any] = []


RUN_ID_ENV = "SENDA_ARGUS_RUN_ID"
MAX_RUN_ID_LENGTH = 128


def _run_id_from_env() -> str | None:
    value = os.environ.get(RUN_ID_ENV, "").strip()
    if not value or len(value) > MAX_RUN_ID_LENGTH:
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        return None
    return value


def register(
    *,
    project: str = "default",
    environment: str = "dev",
    exporters: list[dict[str, Any]] | None = None,
    auto_instrument: bool = False,
    instrument_openai: bool = True,
    instrument_anthropic: bool = True,
    instrument_litellm: bool = True,
    instrument_ollama: bool = True,
    instrument_bedrock: bool = True,
    instrument_vertexai: bool = True,
    instrument_mcp: bool = True,
    instrument_argus_sdk: bool = True,
    instrument_openai_agents: bool = True,
    instrument_openai_realtime: bool = True,
    instrument_model_loading: bool = True,
    rag: dict[str, Any] | None = None,
    capture_prompt: bool = False,
    capture_response: bool = False,
    capture_arguments: bool = False,
    capture_result: bool = False,
    scan_result: bool = True,
    scan_arguments: bool = True,
    scan_input: bool = True,
    access_label_keys: list[str] | tuple[str, ...] | None = None,
    enforce_precheck: bool = False,
    precheck_fail_open: bool = True,
    capture_hash: bool = True,
    redact: bool = True,
    actor: dict[str, Any] | None = None,
    tenant_id: str | None = None,
    session_id: str | None = None,
    conversation_id: str | None = None,
    run_id: str | None = None,
    turn_id: str | None = None,
    agent_id: str | None = None,
    purpose_id: str | None = None,
    agent_hint: str | None = None,
    batch_size: int = 1,
    run_environment: str | None = None,
) -> dict[str, Any]:
    """Configure Senda-Argus Hooks.

    By default this uses JSONL file exporter at ./senda-events.jsonl.
    Missing optional SDKs are ignored, so users can enable auto_instrument safely.
    """
    # 診断や実行を複数のプロセスに分けて動かす利用者は、起動する側が環境変数で実行の識別子を渡す。
    # 引数の明示が環境変数より優先される。値が空か長すぎるか制御文字を含むときは、未指定と同じに扱う。
    if run_id is None:
        run_id = _run_id_from_env()
    exporter_configs = exporters or [{"type": "jsonl", "path": "./senda-events.jsonl"}]
    exporter_instances = [create_exporter(cfg) for cfg in exporter_configs]
    cfg = RuntimeConfig(
        project=project,
        environment=environment,
        capture_prompt=capture_prompt,
        capture_response=capture_response,
        capture_arguments=capture_arguments,
        capture_result=capture_result,
        scan_result=scan_result,
        scan_arguments=scan_arguments,
        enforce_precheck=enforce_precheck,
        precheck_fail_open=precheck_fail_open,
        scan_input=scan_input,
        access_label_keys=tuple(str(k) for k in (access_label_keys or ()) if k),
        capture_hash=capture_hash,
        redact=redact,
        actor=actor or {},
        tenant_id=tenant_id,
        session_id=session_id,
        conversation_id=conversation_id,
        run_id=run_id,
        turn_id=turn_id,
        agent_id=agent_id,
        purpose_id=purpose_id,
        agent_hint=agent_hint,
        run_environment=run_environment,
    )
    bus = EventBus(exporters=exporter_instances, batch_size=batch_size)
    configure(cfg, bus)
    _configure_unjudged_guard(exporter_instances)

    installed = {}
    if auto_instrument:
        if instrument_openai:
            installed["openai"] = _activate(OpenAIInstrumentor())
        if instrument_anthropic:
            installed["anthropic"] = _activate(AnthropicInstrumentor())
        if instrument_litellm:
            installed["litellm"] = _activate(LiteLLMInstrumentor())
        if instrument_ollama:
            installed["ollama"] = _activate(OllamaInstrumentor())
        if instrument_bedrock:
            installed["bedrock"] = _activate(BedrockInstrumentor())
        if instrument_vertexai:
            installed["vertexai"] = _activate(VertexAIInstrumentor())
        if instrument_mcp:
            installed["mcp_python"] = _activate(MCPPythonInstrumentor())
        if instrument_argus_sdk:
            installed["argus_sdk"] = _activate(ArgusSDKInstrumentor())
        if instrument_openai_agents:
            installed["openai_agents"] = _activate(OpenAIAgentsInstrumentor())
        if instrument_openai_realtime:
            installed["openai_realtime"] = _activate(OpenAIRealtimeInstrumentor())
        if instrument_model_loading:
            installed["model_loading"] = _activate(ModelLoadingInstrumentor())

    rag_handle = None
    if rag:
        try:
            from senda_argus_hooks.integrations import instrument_rag

            rag_handle = instrument_rag(**rag)
            _ACTIVE_RAG_INSTRUMENTATIONS.append(rag_handle)
            installed["rag"] = bool(rag_handle.installed())
        except Exception:  # noqa: BLE001 - 計装を有効にできなくても呼び出し元を止めない
            installed["rag"] = False

    # shutdown で止めた canary を、収集を再開したときに始め直す。鍵が設定されていなければ何もしない。
    with contextlib.suppress(Exception):
        from senda_argus_hooks.onboarding import restart_canary_from_env

        restart_canary_from_env()
    return {"project": project, "environment": environment, "instrumentors": installed, "rag": rag_handle}


def _configure_unjudged_guard(exporters: list[Any]) -> None:
    """Argus の送出器があれば、行動の前の確認をその宛先で有効にする。無ければ無効にする。"""
    from senda_argus_hooks.core.precheck import configure_precheck
    from senda_argus_hooks.core.unjudged import configure_guard
    from senda_argus_hooks.exporters.argus import ArgusExporter

    argus = next((e for e in exporters if isinstance(e, ArgusExporter)), None)
    if argus is None:
        configure_guard(None)
        configure_precheck(None)
        return
    configure_guard(argus.endpoint, argus.api_key, timeout=argus.admission_timeout)
    configure_precheck(argus.endpoint, argus.api_key)


def _activate(instrumentor) -> bool:
    try:
        result = instrumentor.instrument()
        if result:
            _ACTIVE_INSTRUMENTORS.append(instrumentor)
        return bool(result)
    except Exception:  # noqa: BLE001 - 計装を有効にできなくても呼び出し元を止めない
        return False


def flush() -> None:
    get_bus().flush()


def shutdown() -> None:
    # 収集を止めるなら canary も止める。止めないと、計装を外した後も生きている印だけが届き、
    # 収集の停止が検知されない。
    with contextlib.suppress(Exception):
        from senda_argus_hooks.onboarding import stop_canary

        stop_canary()
    # 行動の前の確認も外す。残すと、登録を解いた後も audit.mcp_tool_call が古い宛先へ照会し、
    # 行動を止めうる。
    with contextlib.suppress(Exception):
        from senda_argus_hooks.core.unjudged import configure_guard

        configure_guard(None)
    with contextlib.suppress(Exception):
        from senda_argus_hooks.core.precheck import reset_precheck

        reset_precheck()
    flush()
    for rag_handle in list(_ACTIVE_RAG_INSTRUMENTATIONS):  # noqa: PERF101 - 後始末の間に一覧が書き換わっても回す対象を固定する
        with contextlib.suppress(Exception):
            rag_handle.uninstrument()
    _ACTIVE_RAG_INSTRUMENTATIONS.clear()
    for instrumentor in list(_ACTIVE_INSTRUMENTORS):  # noqa: PERF101 - 後始末の間に一覧が書き換わっても回す対象を固定する
        with contextlib.suppress(Exception):
            instrumentor.uninstrument()
    _ACTIVE_INSTRUMENTORS.clear()
    get_bus().shutdown()


def unregister() -> None:
    shutdown()
