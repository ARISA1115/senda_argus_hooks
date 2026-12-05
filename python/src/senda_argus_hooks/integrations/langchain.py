from __future__ import annotations

import ast
import contextlib
import functools
import json
import logging
import time
import urllib.parse
from typing import Any

from senda_argus_hooks.core.hashing import sha256_value
from senda_argus_hooks.core.identity import derive_tool_purpose_id
from senda_argus_hooks.core.instruction_files import (
    collect_instruction_sources,
    system_prompt_line_digests,
    system_prompt_pair_digests,
    system_prompt_semantic_digests,
)
from senda_argus_hooks.core.precheck import ToolCallBlocked, check_tool_call, precheck_enabled
from senda_argus_hooks.core.result_scan import arguments_scan_fields, result_scan_fields
from senda_argus_hooks.core.runtime import emit_event, get_config
from senda_argus_hooks.integrations.llamaindex import (
    _acall_embedding_method_with_argus,
    _call_embedding_method_with_argus,
    _node_text,
    _retrieval_payload,
    _retrieval_result_payload,
)

try:  # Optional dependency. Unit tests use this module without LangChain installed.
    from langchain_core.callbacks import BaseCallbackHandler as _BaseCallbackHandler
except Exception:  # noqa: BLE001  # pragma: no cover - 任意の依存の import 失敗は種類を問わず未導入として扱う
    _BaseCallbackHandler = object

try:  # Optional dependency. 包んだ Embeddings が isinstance で LangChain の Embeddings と判定されるようにする。
    from langchain_core.embeddings import Embeddings as _EmbeddingsBase
except Exception:  # noqa: BLE001 - 任意の依存。無くても読み込めるようにする
    _EmbeddingsBase = object


# 呼び出しごとに積む控えの上限。鍵は呼び出し側が決める値で、終了も失敗も呼ばれずに打ち切られる
# 経路がある。上限が無いと、その打ち切りが続くだけで控えが際限なく伸びる。
MAX_PENDING_RUNS: int = 1024


logger = logging.getLogger("senda_argus_hooks.langchain")


def _remember(store: dict, key: str, value: Any) -> None:
    """控えへ 1 件積む。上限を超えた分は古い順に落とす。

    落とすのは観測の欠落であり、実行そのものには影響しない。上限を設けずに伸ばすと、観測が
    利用者の処理を圧迫する。
    """
    store[key] = value
    if len(store) > MAX_PENDING_RUNS:
        for stale in list(store)[: len(store) - MAX_PENDING_RUNS]:
            store.pop(stale, None)


def _structured_input(input_str: Any, kwargs: dict[str, Any]) -> Any:
    """ツールの入力を構造のまま返す。文字列にした dict は改行が 2 文字になり、2 行目の命令を読めない。"""
    inputs = kwargs.get("inputs")
    if isinstance(inputs, dict):
        return inputs
    if isinstance(input_str, str) and input_str[:1] in "{[":
        for parse in (json.loads, ast.literal_eval):
            with contextlib.suppress(ValueError, SyntaxError, RecursionError, MemoryError, TypeError):
                return parse(input_str)
    return input_str


# アプリが RunnableConfig の metadata に載せる、要求した利用者の所属。{区分の鍵: 値または値の一覧}。
REQUESTER_METADATA_KEY = "argus_requester"


def _retriever_meta(serialized: Any, query: Any, kwargs: dict[str, Any] | None = None) -> dict[str, Any]:
    """retriever の名前と問い合わせを、検索の事象の項目の形へ写す。

    最新の LangChain は serialized に None を渡す。その場合は、コールバックの name と metadata
    (ls_retriever_name、ls_vector_store_provider) から決める。決められないときだけ unknown になる。
    """
    kwargs = kwargs or {}
    metadata = kwargs.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    name = None
    if isinstance(serialized, dict):
        name = serialized.get("name") or (serialized.get("id") or [None])[-1]
    name = name or metadata.get("ls_retriever_name") or kwargs.get("name")
    meta: dict[str, Any] = {"query": query, "retriever_name": name, "retriever_type": name}
    provider = metadata.get("ls_vector_store_provider")
    if provider:
        meta["vector_store"] = str(provider)
    requester = metadata.get(REQUESTER_METADATA_KEY)
    if isinstance(requester, dict):
        meta["requester"] = requester
    return meta


def _rag_query_data(framework: str, meta: dict[str, Any]) -> dict[str, Any]:
    """rag.query.* の項目。LlamaIndex の連携と同じ名前と形にし、検知側の規則を変えずに読ませる。"""
    data = {
        "framework": framework,
        "query_engine": meta.get("retriever_name") or "unknown",
        "query_hash": sha256_value(meta.get("query")),
    }
    if get_config().capture_arguments:
        data["query"] = meta.get("query")
    return data


class SendaArgusCallbackHandler(_BaseCallbackHandler):
    """LangChain callback handler that emits normalized Senda-Argus events.

    The handler is intentionally optional and does not make LangChain a hard
    dependency. Add it to LangChain callback configuration when you want to
    capture framework-level events without application-level audit calls.
    """

    @property
    def raise_error(self) -> bool:
        """実行前の判定が有効なときだけ例外を伝える。登録の前に作ったハンドラーでも、呼び出しの時の設定に従う。"""
        return precheck_enabled()

    def __init__(self, *, framework: str = "langchain", capture_payloads: bool | None = None):
        with contextlib.suppress(TypeError):
            super().__init__()
        self.framework = framework
        self.capture_payloads = capture_payloads
        self._starts: dict[str, float] = {}
        self._messages_hashes: dict[str, str] = {}
        # 指示の行ダイジェストは役割の分かる経路でだけ控える。役割の無い prompts は指示と
        # 利用者入力が 1 つの文字列に混ざるため、利用者の入力を指示として扱ってしまう。
        self._prompt_line_hashes: dict[str, list[str]] = {}
        self._prompt_pair_hashes: dict[str, list[str]] = {}
        self._prompt_semantic_hashes: dict[str, list[str]] = {}
        self._tool_types: dict[str, str] = {}
        self._requested_models: dict[str, str] = {}
        # LLM の接続先のホスト名。Argus が宛先の方針を判定する入力で、接続先の URL から取る。
        self._endpoint_hosts: dict[str, str] = {}
        self._retriever_meta: dict[str, dict[str, Any]] = {}

    def on_llm_start(self, serialized: dict[str, Any], prompts: list[str], **kwargs: Any) -> None:
        run_id = _run_key(kwargs)
        _remember(self._starts, run_id, time.perf_counter())
        _remember(self._messages_hashes, run_id, sha256_value(prompts))
        requested_model = _requested_model(serialized, kwargs)
        if requested_model:
            _remember(self._requested_models, run_id, requested_model)
        endpoint_host = _endpoint_host(serialized, kwargs)
        if endpoint_host:
            _remember(self._endpoint_hosts, run_id, endpoint_host)
        payload = {"serialized": serialized, "prompts": prompts, "kwargs": _safe_kwargs(kwargs)}
        emit_event(
            "llm.request.started",
            source={"component": "integration", "sdk": self.framework, "operation": "on_llm_start"},
            data={"llm": _payload_or_hash("input", payload, self._capture_prompt())},
            status="start",
        )

    def on_chat_model_start(self, serialized: dict[str, Any], messages: list[Any], **kwargs: Any) -> None:
        run_id = _run_key(kwargs)
        _remember(self._starts, run_id, time.perf_counter())
        _remember(self._messages_hashes, run_id, sha256_value(messages))
        requested_model = _requested_model(serialized, kwargs)
        if requested_model:
            _remember(self._requested_models, run_id, requested_model)
        endpoint_host = _endpoint_host(serialized, kwargs)
        if endpoint_host:
            _remember(self._endpoint_hosts, run_id, endpoint_host)
        _sources = collect_instruction_sources({"messages": messages})
        line_hashes = system_prompt_line_digests(*_sources)
        if line_hashes:
            _remember(self._prompt_line_hashes, run_id, line_hashes)
        pair_hashes = system_prompt_pair_digests(*_sources)
        if pair_hashes:
            _remember(self._prompt_pair_hashes, run_id, pair_hashes)
        semantic_hashes = system_prompt_semantic_digests(*_sources)
        if semantic_hashes:
            _remember(self._prompt_semantic_hashes, run_id, semantic_hashes)
        payload = {"serialized": serialized, "messages": messages, "kwargs": _safe_kwargs(kwargs)}
        emit_event(
            "llm.request.started",
            source={"component": "integration", "sdk": self.framework, "operation": "on_chat_model_start"},
            data={"llm": _payload_or_hash("input", payload, self._capture_prompt())},
            status="start",
        )

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        run_id = _run_key(kwargs)
        latency_ms = _latency_ms(self._starts.pop(run_id, None))
        messages_hash = self._messages_hashes.pop(run_id, None)
        requested_model = self._requested_models.pop(run_id, None)
        endpoint_host = self._endpoint_hosts.pop(run_id, None)
        usage = _extract_llm_usage(response)
        payload = _safe_value(response)
        llm_data = _payload_or_hash("output", payload, self._capture_response())
        if messages_hash:
            llm_data["messages_hash"] = messages_hash
        if usage:
            llm_data["usage"] = usage
        # ModelSwapRule 用: リクエスト時に指定したモデルと、レスポンスが自己申告した
        # 実モデルの両方を送出し、Argus 側でモデルすり替えを検知できるようにする。
        if requested_model:
            llm_data["model"] = requested_model
        if endpoint_host:
            llm_data["endpoint_host"] = endpoint_host
        response_model = _extract_response_model(response)
        if response_model:
            llm_data["response_model"] = response_model
        line_hashes = self._prompt_line_hashes.pop(run_id, None)
        if line_hashes:
            llm_data["system_prompt_line_hashes"] = line_hashes
        pair_hashes = self._prompt_pair_hashes.pop(run_id, None)
        if pair_hashes:
            llm_data["system_prompt_pair_hashes"] = pair_hashes
        semantic_hashes = self._prompt_semantic_hashes.pop(run_id, None)
        if semantic_hashes:
            llm_data["system_prompt_semantic_hashes"] = semantic_hashes
        emit_event(
            "llm.request",
            source={"component": "integration", "sdk": self.framework, "operation": "on_llm_end"},
            data={"llm": llm_data},
            status="success",
            latency_ms=latency_ms,
        )

    def on_llm_error(self, error: BaseException, **kwargs: Any) -> None:
        # 失敗した呼び出しの控えも回収する。回収しないと、鍵は呼び出し側が決める値で上限も
        # 無いため、失敗が続くだけで控えが積み上がる。開始で積むものはここで全部落とす。
        run_id = _run_key(kwargs)
        latency_ms = _latency_ms(self._starts.pop(run_id, None))
        self._messages_hashes.pop(run_id, None)
        self._prompt_line_hashes.pop(run_id, None)
        self._prompt_pair_hashes.pop(run_id, None)
        self._prompt_semantic_hashes.pop(run_id, None)
        self._requested_models.pop(run_id, None)
        endpoint_host = self._endpoint_hosts.pop(run_id, None)
        error_llm: dict[str, Any] = {"run_id": str(kwargs.get("run_id")) if kwargs.get("run_id") else None}
        if endpoint_host:
            error_llm["endpoint_host"] = endpoint_host
        emit_event(
            "llm.error",
            source={"component": "integration", "sdk": self.framework, "operation": "on_llm_error"},
            data={"llm": error_llm},
            status="error",
            latency_ms=latency_ms,
            error={"type": error.__class__.__name__, "message": str(error)},
        )

    def on_tool_start(self, serialized: dict[str, Any], input_str: str | dict[str, Any] | None = None, **kwargs: Any) -> None:
        run_id = _run_key(kwargs)
        _remember(self._starts, run_id, time.perf_counter())
        tool_name = _tool_name(serialized, kwargs)
        tool_type = _tool_type(serialized, kwargs)
        _remember(self._tool_types, run_id, tool_type)
        purpose_id = derive_tool_purpose_id(framework=self.framework, tool_name=tool_name, tool_type=tool_type)
        tool = {
            "framework": self.framework,
            "tool_name": tool_name,
            "tool_type": tool_type,
            "purpose_id": purpose_id,
            "arguments_hash": sha256_value(input_str),
        }
        if get_config().capture_arguments:
            tool["arguments"] = input_str
        structured = _structured_input(input_str, kwargs)
        if get_config().scan_arguments:
            tool.update(arguments_scan_fields(structured))
        emit_event(
            "tool_call.requested",
            source={"component": "integration", "sdk": self.framework, "operation": "on_tool_start"},
            data={"tool": tool},
            status="start",
            purpose_id=purpose_id,
        )
        # 記録の後に問い合わせる。止めた呼び出しも、試みとして記録に残す。
        try:
            check_tool_call(tool_name, structured)
        except ToolCallBlocked:
            # 止めた呼び出しには終了の通知が来ない。控えを残すと、拒否のたびに増える。
            self._starts.pop(run_id, None)
            self._tool_types.pop(run_id, None)
            raise

    def on_tool_end(self, output: Any, **kwargs: Any) -> None:
        run_id = _run_key(kwargs)
        latency_ms = _latency_ms(self._starts.pop(run_id, None))
        tool_type = self._tool_types.pop(run_id, "function")
        tool_name = str(kwargs.get("name") or kwargs.get("tool") or "unknown")
        purpose_id = derive_tool_purpose_id(framework=self.framework, tool_name=tool_name, tool_type=tool_type)
        tool = {
            "framework": self.framework,
            "tool_name": tool_name,
            "tool_type": tool_type,
            "purpose_id": purpose_id,
            "result_hash": sha256_value(output),
        }
        if get_config().capture_result:
            tool["result"] = _safe_value(output)
        if get_config().scan_result:
            # 本文を送らない既定でも、戻り値に埋め込まれた指示が注入の規則に届くようにする。
            tool.update(result_scan_fields(_safe_value(output)))
        emit_event(
            "tool_call.completed",
            source={"component": "integration", "sdk": self.framework, "operation": "on_tool_end"},
            data={"tool": tool},
            status="success",
            latency_ms=latency_ms,
            purpose_id=purpose_id,
        )

    def on_retriever_start(self, serialized: dict[str, Any], query: str, **kwargs: Any) -> None:
        run_id = _run_key(kwargs)
        _remember(self._starts, run_id, time.perf_counter())
        meta = _retriever_meta(serialized, query, kwargs)
        _remember(self._retriever_meta, run_id, meta)
        payload = _retrieval_payload(self.framework, query, meta)
        emit_event(
            "rag.query.started",
            source={"component": "integration", "sdk": self.framework, "operation": "on_retriever_start"},
            data={"rag": _rag_query_data(self.framework, meta)},
            status="start",
        )
        emit_event(
            "retrieval.requested",
            source={"component": "integration", "sdk": self.framework, "operation": "on_retriever_start"},
            data={"retrieval": payload},
            status="start",
            purpose_id=payload["purpose_id"],
        )

    def on_retriever_end(self, documents: Any, **kwargs: Any) -> None:
        run_id = _run_key(kwargs)
        latency_ms = _latency_ms(self._starts.pop(run_id, None))
        meta = self._retriever_meta.pop(run_id, {})
        payload = _retrieval_result_payload(self.framework, documents, meta)
        emit_event(
            "retrieval.completed",
            source={"component": "integration", "sdk": self.framework, "operation": "on_retriever_end"},
            data={"retrieval": payload},
            status="success",
            latency_ms=latency_ms,
            purpose_id=payload["purpose_id"],
        )
        items = documents if isinstance(documents, (list, tuple)) else []
        rag = _rag_query_data(self.framework, meta)
        rag["result_hash"] = payload.get("result_hash")
        rag["context_count"] = len(items)
        rag["context_hash"] = sha256_value([_node_text(item) for item in items])
        emit_event(
            "rag.query.completed",
            source={"component": "integration", "sdk": self.framework, "operation": "on_retriever_end"},
            data={"rag": {k: v for k, v in rag.items() if v is not None}},
            status="success",
            latency_ms=latency_ms,
        )

    def on_retriever_error(self, error: BaseException, **kwargs: Any) -> None:
        run_id = _run_key(kwargs)
        latency_ms = _latency_ms(self._starts.pop(run_id, None))
        meta = self._retriever_meta.pop(run_id, {})
        payload = _retrieval_payload(self.framework, meta.get("query"), meta)
        emit_event(
            "retrieval.failed",
            source={"component": "integration", "sdk": self.framework, "operation": "on_retriever_error"},
            data={"retrieval": payload},
            status="error",
            latency_ms=latency_ms,
            error={"type": error.__class__.__name__, "message": str(error)},
            purpose_id=payload["purpose_id"],
        )
        emit_event(
            "rag.query.failed",
            source={"component": "integration", "sdk": self.framework, "operation": "on_retriever_error"},
            data={"rag": _rag_query_data(self.framework, meta)},
            status="error",
            latency_ms=latency_ms,
            error={"type": error.__class__.__name__, "message": str(error)},
        )

    def on_tool_error(self, error: BaseException, **kwargs: Any) -> None:
        run_id = _run_key(kwargs)
        latency_ms = _latency_ms(self._starts.pop(run_id, None))
        tool_type = self._tool_types.pop(run_id, "function")
        tool_name = str(kwargs.get("name") or kwargs.get("tool") or "unknown")
        purpose_id = derive_tool_purpose_id(framework=self.framework, tool_name=tool_name, tool_type=tool_type)
        emit_event(
            "tool_call.failed",
            source={"component": "integration", "sdk": self.framework, "operation": "on_tool_error"},
            data={"tool": {"framework": self.framework, "tool_name": tool_name, "tool_type": tool_type, "purpose_id": purpose_id}},
            status="error",
            latency_ms=latency_ms,
            error={"type": error.__class__.__name__, "message": str(error)},
            purpose_id=purpose_id,
        )

    def on_chain_start(self, serialized: dict[str, Any], inputs: dict[str, Any] | None = None, **kwargs: Any) -> None:
        run_id = _run_key(kwargs)
        _remember(self._starts, run_id, time.perf_counter())
        emit_event(
            "agent.step.started",
            source={"component": "integration", "sdk": self.framework, "operation": "on_chain_start"},
            data={"agent": {"step_type": "chain", "name": _serialized_name(serialized), "input_hash": sha256_value(inputs)}},
            status="start",
        )

    def on_chain_end(self, outputs: dict[str, Any] | None = None, **kwargs: Any) -> None:
        latency_ms = _latency_ms(self._starts.pop(_run_key(kwargs), None))
        emit_event(
            "agent.step.completed",
            source={"component": "integration", "sdk": self.framework, "operation": "on_chain_end"},
            data={"agent": {"step_type": "chain", "output_hash": sha256_value(outputs)}},
            status="success",
            latency_ms=latency_ms,
        )

    def on_chain_error(self, error: BaseException, **kwargs: Any) -> None:
        latency_ms = _latency_ms(self._starts.pop(_run_key(kwargs), None))
        emit_event(
            "agent.step.failed",
            source={"component": "integration", "sdk": self.framework, "operation": "on_chain_error"},
            data={"agent": {"step_type": "chain"}},
            status="error",
            latency_ms=latency_ms,
            error={"type": error.__class__.__name__, "message": str(error)},
        )

    def on_agent_action(self, action: Any, **kwargs: Any) -> None:
        tool_name = getattr(action, "tool", None)
        if tool_name is None and isinstance(action, dict):
            tool_name = action.get("tool")
        # on_tool_start/on_tool_end/on_tool_error と同じ derive_tool_purpose_id を使い、
        # 同一 tool_name であれば宣言時と実行時で purpose_id が一致するようにする。
        # IntentExecutionMismatchRule 相当の突合を LangChain 経路でも成立させるための値。
        # tool_type は AgentAction から取得できないため _tool_type() の既定値 "function" に揃える。
        purpose_id = derive_tool_purpose_id(framework=self.framework, tool_name=tool_name, tool_type="function") if tool_name else None
        data = {"agent": {"action": _safe_value(action), "kwargs": _safe_kwargs(kwargs)}}
        if purpose_id:
            data["selected_tool_purpose_id"] = purpose_id
        emit_event(
            "agent.decision",
            source={"component": "integration", "sdk": self.framework, "operation": "on_agent_action"},
            data=data,
            status="success",
        )

    def on_agent_finish(self, finish: Any, **kwargs: Any) -> None:
        emit_event(
            "agent.run.completed",
            source={"component": "integration", "sdk": self.framework, "operation": "on_agent_finish"},
            data={"agent": {"finish": _safe_value(finish), "kwargs": _safe_kwargs(kwargs)}},
            status="success",
        )

    def _capture_prompt(self) -> bool:
        return get_config().capture_prompt if self.capture_payloads is None else self.capture_payloads

    def _capture_response(self) -> bool:
        return get_config().capture_response if self.capture_payloads is None else self.capture_payloads


def _contained(method: Any) -> Any:
    """観測の例外を止める。raise_error はハンドラーの全コールバックに効くため、実行の判定以外は伝えない。"""

    @functools.wraps(method)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return method(*args, **kwargs)
        except Exception:  # noqa: BLE001 - 観測の失敗で利用者の処理を止めない
            logger.warning("langchain_callback_failed", exc_info=True)
            return None

    return wrapper


for _callback in [n for n in vars(SendaArgusCallbackHandler) if n.startswith("on_") and n != "on_tool_start"]:
    setattr(SendaArgusCallbackHandler, _callback, _contained(getattr(SendaArgusCallbackHandler, _callback)))


def _payload_or_hash(key: str, value: Any, capture: bool) -> dict[str, Any]:
    return {key: _safe_value(value)} if capture else {f"{key}_hash": sha256_value(value)}


def _extract_llm_usage(response: Any) -> dict[str, int] | None:
    llm_output = getattr(response, "llm_output", None)
    if isinstance(response, dict) and llm_output is None:
        llm_output = response.get("llm_output")
    if not isinstance(llm_output, dict):
        return None
    usage = llm_output.get("token_usage") or llm_output.get("usage")
    if not isinstance(usage, dict):
        return None
    input_tokens = usage.get("prompt_tokens") or usage.get("input_tokens")
    output_tokens = usage.get("completion_tokens") or usage.get("output_tokens")
    result: dict[str, int] = {}
    if input_tokens is not None:
        result["input_tokens"] = int(input_tokens)
    if output_tokens is not None:
        result["output_tokens"] = int(output_tokens)
    return result or None


def _requested_model(serialized: dict[str, Any] | None, kwargs: dict[str, Any]) -> str | None:
    """リクエスト時に指定されたモデル識別子を抽出する。

    LangChain の callback は invocation_params (実行時パラメータ) に model /
    model_name を載せる。無い場合は serialized の kwargs から取得する。
    """
    invocation_params = kwargs.get("invocation_params")
    if isinstance(invocation_params, dict):
        model = invocation_params.get("model") or invocation_params.get("model_name")
        if isinstance(model, str) and model.strip():
            return model
    serialized_kwargs = (serialized or {}).get("kwargs")
    if isinstance(serialized_kwargs, dict):
        model = serialized_kwargs.get("model") or serialized_kwargs.get("model_name")
        if isinstance(model, str) and model.strip():
            return model
    return None


# LLM のクライアントが接続先の URL を持つ項目の名前。LangChain の各クライアントの設定名の和集合。
_ENDPOINT_KEYS: tuple[str, ...] = (
    "base_url",
    "openai_api_base",
    "api_base",
    "azure_endpoint",
    "endpoint",
    "endpoint_url",
    "anthropic_api_url",
    "ollama_base_url",
    "host",
)


def _endpoint_host(serialized: dict[str, Any] | None, kwargs: dict[str, Any]) -> str | None:
    """LLM のクライアントの接続先 URL から、ホスト名だけを取り出す。

    接続先は、実行時パラメータ (invocation_params)、シリアライズされた設定 (serialized の kwargs) の順で探す。
    資格情報 (URL の利用者の情報) とパスとクエリは取り込まず、小文字のホスト名だけを返す。
    ポートの違いで宛先を取り違えないよう、ポートも載せない。接続先が読めないときは None を返し、推測しない。
    """
    candidates: list[dict[str, Any]] = []
    params = kwargs.get("invocation_params")
    if isinstance(params, dict):
        candidates.append(params)
    ser_kwargs = (serialized or {}).get("kwargs")
    if isinstance(ser_kwargs, dict):
        candidates.append(ser_kwargs)
    for source in candidates:
        for key in _ENDPOINT_KEYS:
            value = source.get(key)
            if not isinstance(value, str) or not value.strip():
                continue
            raw = value.strip()
            try:
                host = urllib.parse.urlsplit(raw if "://" in raw else f"//{raw}").hostname
            except ValueError:
                host = None
            if host:
                return host.lower().rstrip(".")
    return None


def _extract_response_model(response: Any) -> str | None:
    """LLMResult がレスポンス側で自己申告した実モデル識別子を抽出する。

    LangChain の LLMResult は llm_output に model_name (OpenAI 系) または
    model を載せる。取得できない場合は None。
    """
    llm_output = getattr(response, "llm_output", None)
    if llm_output is None and isinstance(response, dict):
        llm_output = response.get("llm_output")
    if not isinstance(llm_output, dict):
        return None
    model = llm_output.get("model_name") or llm_output.get("model")
    if isinstance(model, str) and model.strip():
        return model
    return None


def _run_key(kwargs: dict[str, Any]) -> str:
    return str(kwargs.get("run_id") or kwargs.get("parent_run_id") or "default")


def _latency_ms(start: float | None) -> int | None:
    return int((time.perf_counter() - start) * 1000) if start is not None else None


def _safe_kwargs(kwargs: dict[str, Any]) -> dict[str, Any]:
    return {k: str(v) if k.endswith("_id") else _safe_value(v) for k, v in kwargs.items() if k not in {"callbacks", "manager"}}


def _safe_value(value: Any) -> Any:
    for attr in ("model_dump", "dict"):
        if hasattr(value, attr):
            with contextlib.suppress(Exception):
                return getattr(value, attr)()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_safe_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _safe_value(v) for k, v in value.items()}
    return str(value)


def _serialized_name(serialized: dict[str, Any] | None) -> str | None:
    if not serialized:
        return None
    return serialized.get("name") or serialized.get("id") or serialized.get("repr")


def _tool_name(serialized: dict[str, Any] | None, kwargs: dict[str, Any]) -> str:
    return str(kwargs.get("name") or kwargs.get("tool") or _serialized_name(serialized) or "unknown")


def _tool_type(serialized: dict[str, Any] | None, kwargs: dict[str, Any]) -> str:
    return str(kwargs.get("tool_type") or (serialized or {}).get("tool_type") or "function")


class ArgusEmbeddings(_EmbeddingsBase):
    """LangChain の Embeddings を包み、埋め込みの呼び出しで embedding.requested と completed を送る。

    LangChain の Embeddings はコールバックを持たず、ハンドラーだけでは埋め込みの呼び出しを捉えられない。
    包んだオブジェクトを、元の Embeddings と同じに使える。LangChain が入っている環境では Embeddings を継ぐため、
    ベクトルストアが行う isinstance の判定にも通る。元のオブジェクトは変えない。
    """

    def __init__(self, embeddings: Any, *, provider: str | None = None, model: str | None = None, framework: str = "langchain") -> None:
        self._embeddings = embeddings
        self._framework = framework
        self._provider = provider
        self._model = model or _embedding_model_name(embeddings)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._embeddings, name)

    def _call(self, method: str, text: Any, count: int | None, *args: Any, **kwargs: Any) -> Any:
        return _call_embedding_method_with_argus(
            getattr(self._embeddings, method),
            text,
            *args,
            framework=self._framework,
            provider=self._provider,
            model=self._model,
            input_count=count,
            operation=method,
            **kwargs,
        )

    async def _acall(self, method: str, text: Any, count: int | None, *args: Any, **kwargs: Any) -> Any:
        return await _acall_embedding_method_with_argus(
            getattr(self._embeddings, method),
            text,
            *args,
            framework=self._framework,
            provider=self._provider,
            model=self._model,
            input_count=count,
            operation=method,
            **kwargs,
        )

    def embed_query(self, text: str, *args: Any, **kwargs: Any) -> Any:
        return self._call("embed_query", text, 1, *args, **kwargs)

    def embed_documents(self, texts: list[str], *args: Any, **kwargs: Any) -> Any:
        return self._call("embed_documents", texts, len(texts), *args, **kwargs)

    async def aembed_query(self, text: str, *args: Any, **kwargs: Any) -> Any:
        return await self._acall("aembed_query", text, 1, *args, **kwargs)

    async def aembed_documents(self, texts: list[str], *args: Any, **kwargs: Any) -> Any:
        return await self._acall("aembed_documents", texts, len(texts), *args, **kwargs)


def _embedding_model_name(embeddings: Any) -> str | None:
    for attr in ("model", "model_name", "_model", "_model_name"):
        value = getattr(embeddings, attr, None)
        if value:
            return str(value)
    return embeddings.__class__.__name__


def instrument_embeddings(embeddings: Any, *, provider: str | None = None, model: str | None = None) -> ArgusEmbeddings:
    """LangChain の Embeddings を包んで返す。ベクトルストアへ渡す Embeddings を、この戻り値に置き換える。"""
    return ArgusEmbeddings(embeddings, provider=provider, model=model)
