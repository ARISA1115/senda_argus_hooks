# Senda-Argus Hooks

> **Repository note (v0.6.0):** The Python package now lives under `python/` in the multi-runtime repository. Python import names and CLI entry points are unchanged.


Senda-Argus Hooks is a hook-only observability SDK for LLM, MCP, agent runtime, and RAG audit events.

It collects normalized execution events from SDK hooks, monkey patches, and runtime hooks without requiring application-level `audit.event()` calls or business logic changes in agent applications.

The collected events are designed for downstream analysis, correlation, risk scoring, alerting, and visualization by external systems such as Argus.

> **Patent Notice**
> Certain concepts and techniques related to Senda-Argus, including AI agent execution trace collection, decision trace reconstruction, and runtime audit event correlation, are patent pending in Japan.
> This notice does not change the terms of the Apache License 2.0 applicable to this repository.

## Features

* Hook-only event collection
* No required `audit.event()` calls in application logic
* LLM request and error event collection
* Native Ollama Python SDK hook for `ollama.chat(...)` and `ollama.Client.chat(...)`
* MCP tool call request, completion, and failure event collection
* Generic non-MCP tool call request, completion, and failure event collection
* RAG retrieval, embedding, and query lifecycle event collection
* OpenAI Agents SDK, LangChain, LangGraph, and LlamaIndex integration examples
* Langflow example integration for GUI-built agent, RAG, and MCP workflows
* Agent and PromptOps runtime event examples
* JSONL, stdout, null, and Parquet exporters
* Redaction and capture controls
* Stable correlation identifiers:

  * `agent_id`
  * `purpose_id`
  * `mcp_profile_id`
* CLI tools for validation, inspection, trace viewing, statistics, and conversion
* Unit tests that do not require external API keys

## v0.5.0 verification summary

The v0.5.0 release adds native Ollama Python SDK instrumentation and a Langflow example integration. The following local verification was completed on macOS with an Apple Silicon arm64 Python 3.12 environment:

* `pytest` passed with the Ollama SDK instrumentor tests included.
* `ollama.Client.chat(...)` was verified against `argus-qwen25-14b-toolplan:latest`.
* Langflow started successfully and loaded custom components from `LANGFLOW_COMPONENTS_PATH`.
* A Langflow custom component calling `ollama.Client.chat(...)` emitted a privacy-safe `llm.request` event to JSONL.
* `senda-hooks validate` returned `valid: true`.
* `senda-hooks inspect --summary` reported one `llm.request` event for the Langflow/Ollama smoke test.

The verified event included `source.sdk = "ollama"`, `source.operation = "Client.chat"`, `model = "argus-qwen25-14b-toolplan:latest"`, and `security.redacted = true`. Raw prompt and response bodies were not stored by default; hashes and metadata were emitted instead.

## Hook targets

| Target                         | Status             | Hook approach                  | Test coverage                  | Typical events                                                               |
| ------------------------------ | ------------------ | ------------------------------ | ------------------------------ | ---------------------------------------------------------------------------- |
| OpenAI SDK                     | Experimental       | SDK method hook / monkey patch | Fake SDK hook test             | `llm.request`, `llm.error`                                                   |
| Anthropic SDK                  | Experimental       | SDK method hook / monkey patch | Fake SDK hook test             | `llm.request`, `llm.error`                                                   |
| LiteLLM                        | Experimental       | SDK method hook / monkey patch | Fake SDK hook test             | `llm.request`, `llm.error`                                                   |
| Ollama Python SDK              | Experimental       | SDK method hook / monkey patch | Fake SDK hook test             | `llm.request`, `llm.error`                                                   |
| MCP Python SDK                 | Experimental       | Client/session hook            | Fake `ClientSession` hook test | `mcp.tool_call.requested`, `mcp.tool_call.completed`, `mcp.tool_call.failed` |
| Local model loading | Experimental | Function hook / monkey patch | Real `joblib` and `safetensors` load tests | `model.loaded` |
| OpenAI Agents SDK | Experimental | Runner hook / trace processor helper | Real SDK import/patch smoke test; invalid API key error-path test | `agent.run.*`, `agent.step.*`, `tool_call.*`, `llm.*` |
| OpenAI Realtime voice session | Experimental | Connection send/receive hook for the OpenAI SDK and the Agents SDK realtime model | Recorded event replay; real SDK class patch check | `llm.request`, `tool_call.*`, `agent.decision`, `mcp.tool_call.completed` |
| LangChain | Experimental | Callback handler | Real `CallbackManager` smoke test | `llm.*`, `tool_call.*`, `agent.step.*`, `agent.decision` |
| LangGraph | Experimental | Stream wrapper / event stream integration | Real `StateGraph` stream smoke test | `agent.run.*`, `agent.step.*` |
| LlamaIndex / RAG | Experimental | `register(..., rag={...})` / `instrument_rag()` / wrapper helpers | Fake component tests; `register(..., rag={...})` smoke test | `retrieval.*`, `embedding.*`, `rag.query.*` |
| Langflow | Example | Custom component helper / LangChain callback reuse / SDK hooks | Compile smoke test; local custom component smoke test | `llm.*`, `tool_call.*`, `mcp.tool_call.*`, `retrieval.*`, `agent.step.*` |
| Built-in mock MCP client | Tested | Runtime hook example | Unit test | `mcp.tool_call.requested`, `mcp.tool_call.completed`, `mcp.tool_call.failed` |
| PromptOps / Agent examples     | Tested as examples | Runtime hook example           | Unit test                      | `agent.decision`, `promptops.run.completed`                                  |
| Built-in Ollama example client | Example            | Runtime hook example           | Example client hook            | `llm.request`, `llm.error`                                                   |

External SDK integrations are marked as experimental because SDK internal class names and method locations may change between releases. The repository includes fake SDK compatibility tests to validate hook behavior without requiring real API keys.

## Integration status

Senda-Argus Hooks separates low-level SDK hooks from framework integrations.

* SDK hooks use method hooks or monkey patches where appropriate.
* Framework integrations use callback handlers, stream wrappers, or best-effort runner hooks.
* External framework packages are optional and are not required by the base installation.

| Integration | Status | Integration type | Introduced | Notes |
|---|---|---|---:|---|
| OpenAI SDK | Experimental | SDK method hook / monkey patch | v0.2.0 | Captures `llm.request` and `llm.error` where supported |
| Anthropic SDK | Experimental | SDK method hook / monkey patch | v0.2.0 | Captures `llm.request` and `llm.error` where supported |
| LiteLLM | Experimental | SDK method hook / monkey patch | v0.2.0 | Wrapper SDKs may also invoke lower-level provider SDKs |
| Ollama Python SDK | Experimental | SDK method hook / monkey patch | v0.5.0 | Captures native `ollama.chat(...)` and `ollama.Client.chat(...)` calls; install optional `ollama` package separately |
| MCP Python SDK | Experimental | Client/session hook | v0.2.0 | Captures MCP `ClientSession.call_tool` lifecycle events |
| OpenAI Agents SDK | Experimental | Runner/tracing integration | v0.3.0 | Captures agent run lifecycle events and tracing-style spans |
| LangChain | Experimental | Callback handler | v0.3.0 | Captures LLM, tool, chain, and agent callback events |
| LangGraph | Experimental | Stream wrapper / event stream integration | v0.3.0 | Captures graph run and step events from streamed execution |
| LlamaIndex / RAG | Experimental | `register(..., rag={...})` / `instrument_rag()` / wrapper helpers | v0.4.0 | Captures retrieval, embedding, and query lifecycle events |
| Langflow | Example | Custom component helper / LangChain callback reuse / SDK hooks | v0.5.0 example | Use `examples/langflow/` to monitor Langflow-based agent, RAG, and MCP workflows |
| Built-in mock MCP client | Tested | Runtime hook example | v0.2.0 | Used for local tests and smoke tests |
| PromptOps examples | Tested as examples | Runtime hook example | v0.2.0 | Used for local tests and smoke tests |
| Built-in Ollama example client | Example | Runtime hook example | v0.2.0 | Useful for local error-path checks |

Real API success-path tests for OpenAI, Anthropic, and LiteLLM require valid provider API keys. Public tests do not require external API keys. Error-path tests with invalid credentials are useful for confirming that SDK hooks emit `llm.error` events.

When multiple SDK hooks are enabled at the same time, wrapper SDKs such as LiteLLM may also call lower-level provider SDKs. In that case, multiple events may be emitted for a single application-level request. Disable lower-level hooks if you only want wrapper-level events.


## Local model loading hook

When the process loads a model artifact from a local path, the hooks emit `model.loaded`. The wrapped functions are `torch.load`, `safetensors.torch.load_file`, `safetensors.numpy.load_file`, and `joblib.load`. None of these packages is a dependency of the base installation; a function is wrapped only when its package is importable.

The event carries `data.model` with:

* `loader`: the function used, for example `torch.load`
* `artifact_path`: the absolute path that was loaded
* `format`: detected from the first bytes of the file, not from the file name. `pickle`, `pytorch_zip`, and `joblib` can run code while loading. `safetensors` and `gguf` do not. Anything else is `unknown`
* `artifact_hash`: SHA-256 of the whole file. Files larger than `SENDA_ARGUS_MODEL_DIGEST_MAX_BYTES` (default 64 GiB) get no digest and `digest_truncated: true`
* `weights_only`: for `torch.load`, the value passed by the caller, or `null` when not passed

Loads from a file object instead of a path carry only `loader`, `format: unknown`, and `source: file_object`. Set `SENDA_ARGUS_INSTRUMENT_MODEL_LOADING=0` to turn the hook off in the zero-code bootstrap, or pass `instrument_model_loading=False` to `register(...)`.

## Ollama Python SDK hook

Senda-Argus Hooks supports the official Ollama Python SDK as an optional instrumentor. The `ollama` package is not a required dependency of the base installation. Install it only when you need local Ollama SDK tracing:

```bash
pip install ollama
# or
pip install 'senda-argus-hooks[ollama]'
```

Supported in v0.5.0:

* `ollama.chat(...)`
* `ollama.Client.chat(...)`

Example:

```python
import ollama
from senda_argus_hooks import register, flush, shutdown

register(
    project="ollama-local-test",
    environment="local",
    auto_instrument=True,
    exporters=[{"type": "jsonl", "path": "./logs/ollama-events.jsonl"}],
    capture_prompt=False,
    capture_response=False,
    redact=True,
)

try:
    client = ollama.Client(host="http://127.0.0.1:11434")
    client.chat(
        model="argus-qwen25-14b-toolplan:latest",
        messages=[{"role": "user", "content": "Why is tool-call logging important?"}],
    )
finally:
    flush()
    shutdown()
```

Current limitations:

* Streaming calls are recorded as request/error events and successful returned stream objects are not expanded into per-chunk events.
* `ollama.AsyncClient`, `generate()`, and `embeddings()` are planned for a future release.

Local verification command:

```bash
mkdir -p logs
export OLLAMA_BASE_URL="http://127.0.0.1:11434"
export OLLAMA_MODEL="argus-qwen25-14b-toolplan:latest"
export ARGUS_EXPORT_PATH="./logs/langflow-events.jsonl"

python examples/ollama_sdk_basic.py
senda-hooks validate ./logs/langflow-events.jsonl
senda-hooks inspect ./logs/langflow-events.jsonl --summary
```

Expected summary:

```json
{
  "count": 1,
  "event_types": {
    "llm.request": 1
  }
}
```

## Langflow example integration

Langflow support is provided as an example integration under `examples/langflow/`.

Langflow workflows may combine LLM providers, LangChain-compatible components, LangGraph-style agent flows, RAG retrievers, MCP tools, and custom Python components. Senda-Argus Hooks can be registered near the beginning of a Langflow flow to collect normalized audit events from these execution paths where hooks and callbacks are available.

Recommended approaches:

* Add `examples/langflow/custom_component_senda_argus_register.py` as a Langflow custom component.
* Use `senda_argus_hooks.integrations.langflow.register_langflow_hooks()` from a Python/custom component.
* Use `senda_argus_hooks.integrations.langflow.langflow_callback_handler()` for LangChain-compatible Langflow components that accept callbacks.
* Enable MCP hooks when the Langflow flow connects to external MCP servers.
* For guaranteed Ollama SDK-level logging, call `ollama.chat(...)` or `ollama.Client.chat(...)` from a Langflow custom component after registering hooks.

Default privacy posture for the example is prompt/response capture disabled, tool argument capture enabled, result-body capture disabled, and redaction enabled.

### Verified Langflow + Ollama SDK path

The v0.5.0 local smoke test verified this path:

```text
Langflow custom component
  -> senda_argus_hooks.register(auto_instrument=True)
  -> ollama.Client.chat(model="argus-qwen25-14b-toolplan:latest")
  -> JSONL exporter
  -> senda-hooks validate / inspect
```

Observed event characteristics:

* `event_type`: `llm.request`
* `source.sdk`: `ollama`
* `source.operation`: `Client.chat`
* `model`: `argus-qwen25-14b-toolplan:latest`
* `security.redacted`: `true`
* raw prompt and response bodies disabled by default
* prompt, message, argument, and response hashes emitted for correlation

### Important Langflow note

Langflow built-in nodes may use internal HTTP clients or framework-specific wrappers instead of the provider SDK directly. SDK-level hooks only observe calls that pass through supported SDK surfaces such as `ollama.Client.chat(...)`, OpenAI SDK methods, Anthropic SDK methods, LiteLLM methods, MCP client methods, or supported callback integrations.

If a built-in Langflow Ollama node does not emit events, use one of these approaches:

* call the Ollama SDK from a Langflow custom component
* pass the Senda-Argus LangChain callback handler to LangChain-compatible components
* add a future HTTP/client-level instrumentor for the specific built-in component implementation

## Agentic AI security monitoring

AI workflow platforms can become high-value attack surfaces because they often hold LLM provider keys, cloud credentials, database credentials, MCP connection details, internal tool access, and RAG data source access.

Senda-Argus Hooks is intended to help monitor not only prompt and response activity, but also tool execution, MCP calls, RAG retrieval, retries, and workflow behavior across agentic AI applications. This helps investigate suspicious patterns such as unexpected tool usage, calls to unapproved MCP servers, unusual RAG source access, repeated failure-and-retry behavior, and potentially destructive database or system operations.

See `docs/use-cases/agentic-ransomware-monitoring.md` for the recommended detection and monitoring model.

## Tested SDK versions

Senda-Argus Hooks uses SDK method hooks and monkey patches. Compatibility may vary when SDK internals change.

The following versions were installed in a clean virtual environment and used for smoke testing.

| Target | Tested version | Test type | Status |
|---|---:|---|---|
| OpenAI SDK | 2.30.0 | Import/patch smoke test; real SDK error-path hook test with `AuthenticationError` | Experimental |
| Anthropic SDK | 0.112.0 | Import/patch smoke test; real SDK error-path hook test with `AuthenticationError` | Experimental |
| LiteLLM | 1.83.7 | Import/patch smoke test; real SDK error-path hook test with provider authentication failure | Experimental |
| MCP Python SDK | 1.28.0 | Import/patch smoke test; fake `ClientSession` unit test; built-in mock MCP hook smoke test | Experimental |
| OpenAI Agents SDK | Installed in real SDK smoke test | Import/patch smoke test; invalid API key error-path test; verified `agent.run.started`, `agent.run.failed` | Experimental |
| LangChain | Installed in real SDK smoke test | Real `CallbackManager` smoke test; verified `llm.request.started`, `llm.request`, `tool_call.requested`, `tool_call.completed` | Experimental |
| LangGraph | Installed in real SDK smoke test | Real `StateGraph.stream` wrapper smoke test; verified `agent.run.started`, `agent.step.completed`, `agent.run.completed` | Experimental |
| LlamaIndex / RAG | Optional / wrapper based | `register(..., rag={...})` smoke test; verified `retrieval.requested`, `retrieval.completed`, `embedding.requested`, `embedding.completed`, `rag.query.started`, `rag.query.completed`; `senda-hooks retrievals` verified | Experimental |
| Ollama Python SDK | 0.6.2 local smoke test / optional | Fake SDK hook test for `ollama.chat` and `Client.chat`; local `argus-qwen25-14b-toolplan:latest` smoke test verified `llm.request` | Experimental |
| Langflow | Local macOS arm64 Python 3.12 smoke test | Custom component using `ollama.Client.chat(...)`; verified JSONL `llm.request` and CLI validation | Example |
| Built-in mock MCP client | packaged | Unit test and hook smoke test | Tested |
| PromptOps examples | packaged | Unit test and hook smoke test | Tested |
| Built-in Ollama example client | packaged | Error-path hook smoke test | Example |

## What is collected

### Common event fields

Each event is normalized with common fields such as:

* `schema_version`
* `event_id`
* `trace_id`
* `span_id`
* `parent_span_id`
* `timestamp`
* `project`
* `environment`
* `event_type`
* `source`
* `actor`
* `data`
* `security`
* `status`
* `latency_ms`
* `error`

These fields are intended to make LLM calls, MCP tool calls, and agent runtime events reconstructable as a trace.

### LLM events

Typical LLM events include:

* `llm.request`
* `llm.error`

Depending on the SDK and capture settings, LLM event data may include:

* provider
* operation
* model
* input hash
* output hash
* prompt or message payload, if enabled
* response payload, if enabled
* latency
* error type and message

Prompt and response capture is configurable and can be disabled for privacy and security.

### MCP tool call events

MCP tool calls are split into lifecycle events:

* `mcp.tool_call.requested`
* `mcp.tool_call.completed`
* `mcp.tool_call.failed`

MCP event data may include:

* MCP server name
* normalized MCP server URL
* tool name
* capability
* arguments hash
* result hash
* arguments, if enabled
* result, if enabled
* `purpose_id`
* `mcp_profile_id`
* latency
* error details

### Generic tool call events

Non-MCP tools from agent frameworks such as OpenAI Agents SDK, LangChain, and LangGraph may emit generic tool call lifecycle events:

* `tool_call.requested`
* `tool_call.completed`
* `tool_call.failed`

Generic tool event data may include:

* framework name
* tool name
* tool type
* operation
* target
* arguments hash
* result hash
* `purpose_id`
* latency
* error details

Generic `tool_call.*` events are intended for tools that are not necessarily MCP tools, such as Python functions, HTTP APIs, shell commands, file operations, retrievers, browser actions, cloud APIs, and collaboration tools.

### RAG retrieval and embedding events

v0.4.0 adds RAG-oriented audit events for knowledge access. These events are intended to show what knowledge source was searched and what embedding/retrieval activity happened before an LLM response was generated.

Typical RAG events include:

* `retrieval.requested`
* `retrieval.completed`
* `retrieval.failed`
* `embedding.requested`
* `embedding.completed`
* `embedding.failed`
* `rag.query.started`
* `rag.query.completed`
* `rag.query.failed`

Retrieval event data may include:

* framework name
* retriever name
* retriever type
* query hash
* `top_k`
* index name
* collection name
* vector store
* result count
* document ID hash
* chunk ID hash
* score min/max
* per-document entries (`documents`): the document ID hash, the content hash and, when `access_label_keys` is set, the hashed access labels
* `permission_filter` (LlamaIndex retrievers whose filters can be read)
* `requester_groups` (hashed groups set with `requester_scope`)
* `purpose_id`
* latency
* error details

Embedding event data may include:

* framework name
* provider
* model
* input hash
* input count
* input length
* vector dimension
* vector count
* vector hash
* `purpose_id`

#### Per-document signals and access labels

`documents` carries one entry per retrieved document: `id` (hash of the document ID, then the `id` attribute, then `metadata["source"]`), `hash` (hash of the text) and `labels`. Raw text and raw metadata are never sent.

Set `access_label_keys` (`register(access_label_keys=["department", "acl"])` or `SENDA_ARGUS_ACCESS_LABEL_KEYS=department,acl`) to the metadata keys your documents use for access control. Each value is sent as the hash of the key/value pair. Argus does not interpret the labels; it compares them with `requester_groups`.

```python
from senda_argus_hooks.integrations import requester_scope

with requester_scope({"department": "sales"}):
    retriever.retrieve(question)
```

With LangChain, put the same mapping in the run config: `config={"metadata": {"argus_requester": {"department": "sales"}}}`. The requester is a claim made by your application and is never used as a permission decision by Argus.

#### LangChain

`SendaArgusCallbackHandler` sends `rag.query.started` / `rag.query.completed` (with `context_count` and `context_hash`, same shape as LlamaIndex) next to `retrieval.*`. Newer LangChain versions pass `serialized=None`; the retriever name then comes from `metadata["ls_retriever_name"]` or the callback `name`. LangChain embeddings have no callbacks, so wrap them: `embeddings = instrument_embeddings(OpenAIEmbeddings())`.

Raw retrieval queries and embedding inputs follow the same capture/redaction controls as tool arguments. Raw retrieved results follow `capture_result`. Hashes are emitted by default for correlation without storing full content.

### Agent and framework runtime events

Agent frameworks and runtime examples may emit:

* `agent.run.started`
* `agent.run.completed`
* `agent.run.failed`
* `agent.step.started`
* `agent.step.completed`
* `agent.step.failed`
* `agent.decision`
* `agent.handoff.started`
* `agent.handoff.completed`
* `promptops.run.completed`
* `promptops.error`

These events are useful for reconstructing agent execution flow, graph steps, callback activity, tool usage, and final run completion.

### Agent and PromptOps events

Agent and PromptOps examples may emit:

* `agent.decision`
* `promptops.run.completed`
* `promptops.error`

These events are useful for correlating tool usage with agent-level decisions and run completion.

## Identity model

Senda-Argus Hooks separates execution identity from capability and purpose identity.

### `agent_id`

`agent_id` identifies the execution origin.

It is generated from runtime metadata such as:

* project
* environment
* SDK or runtime source
* optional agent hint

This is intended to answer:

> Which agent or runtime produced this event?

### `purpose_id`

`purpose_id` identifies a capability or purpose grouping.

It is derived from MCP-related metadata such as:

* MCP server name
* normalized MCP server URL
* tool name
* capability
* optional tool schema hash
* optional tool description hash

For non-MCP tools, `purpose_id` can also be derived from framework/tool metadata such as:

* framework name
* tool name
* tool type
* operation
* target
* optional input schema hash
* optional tool description hash

For RAG retrieval and embedding events, `purpose_id` can be derived from stable knowledge-access metadata such as:

* framework name
* retriever name
* retriever type
* index name
* collection name
* vector store
* embedding provider
* embedding model

This allows different agent implementations to be grouped together when they use the same MCP endpoint, tool capability, framework-level tool profile, retriever/index, or embedding model.

This is intended to answer:

> Which external capability or purpose does this event represent?

### `mcp_profile_id`

`mcp_profile_id` identifies an MCP server or tool profile.

It is derived from MCP server metadata such as:

* server name
* normalized server URL
* optional tool profile information

This is intended to answer:

> Which MCP server profile was used?

### Device key and who sent it

`agent_id` is declared by the caller, and an organization API key does not say which device sent a record. A device key lets Argus decide the device from a signature instead of from the body.

Register a device once. An admin issues a one-time registration code in Argus, then:

```bash
senda-hooks device register --endpoint https://argus.example --code <registration code>
```

The command prints a URL and a short code. Open the URL, sign in with your organization SSO and approve the code. The person is bound to the device by that SSO approval. The OS user name is sent only as a self-declared value. An organization API key alone cannot register a device.

After registration every record, discard report, MCP scan and hook decision request carries these headers, computed over the exact request body:

| Header | Content |
|---|---|
| `X-Argus-Device-Id` | device identifier |
| `X-Argus-Device-Ts` | send time in epoch seconds |
| `X-Argus-Device-Seq` | per-device sequence number |
| `X-Argus-Device-Sig` | hex HMAC-SHA256 of `argus-device-v1`, device id, ts, seq and the SHA-256 of the body, joined by newlines |
| `X-Argus-Device-User`, `X-Argus-Device-Host` | self-declared OS user and host name, not signed |

The key is stored in `~/.config/senda-argus/device.json` with owner-only permissions, or in the file named by `SENDA_ARGUS_DEVICE_FILE`. A key file readable by other users is ignored. CI, containers and serverless runtimes have no place for a file: set `SENDA_ARGUS_DEVICE_ID` and `SENDA_ARGUS_DEVICE_SECRET` to a short-lived workload key issued by an admin.

Without a key nothing changes: records are sent unsigned and Argus stores them as unverified until the organization enforces device keys. `senda-hooks device status` shows the registration and `senda-hooks device renew` replaces the key before it expires.

## Installation

### Local development install

```bash
git clone <repository-url>
cd senda_argus_hooks

python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install -e .
```

### Install with development dependencies

```bash
python -m pip install -e ".[dev]"
```

### Install with Parquet support

```bash
python -m pip install -e ".[parquet]"
```

### Install with development and Parquet support

```bash
python -m pip install -e ".[dev,parquet]"
```

### Optional framework SDKs

External framework SDKs are optional. Install only the packages you use in your application.

```bash
python -m pip install openai-agents langchain langgraph llama-index-core
```

Package names and versions may vary by project and release. Senda-Argus Hooks does not require these packages for the base installation or unit tests.

## Basic usage

Register hooks near the application entry point.

```python
from senda_argus_hooks import register, shutdown

register(
    project="example-agent",
    environment="dev",
    auto_instrument=True,
    exporters=[{"type": "jsonl", "path": "./logs/events.jsonl"}],
    capture_prompt=False,
    capture_response=False,
    capture_arguments=True,
    capture_result=False,
    redact=True,
)

# Run your normal LLM / Agent / MCP application here.
# No application-level audit.event() call is required.

shutdown()
```

For long-running applications, call `shutdown()` during graceful termination.

## Hook-only design

Senda-Argus Hooks does not require agent applications to call `audit.event()` directly.

Application code should continue to call LLM SDKs, MCP clients, or agent frameworks normally. Hooks collect runtime events from supported SDK or runtime surfaces.

Recommended usage:

```python
from senda_argus_hooks import register

register(auto_instrument=True)
```

Avoid adding audit-specific calls to agent business logic unless you explicitly want custom application events.

## Framework integrations

### OpenAI Agents SDK

OpenAI Agents SDK integration is experimental.

When `auto_instrument=True` is enabled, Senda-Argus Hooks attempts a best-effort patch of supported OpenAI Agents SDK runner methods when the SDK is installed.

```python
from senda_argus_hooks import register, shutdown

register(
    project="openai-agents-app",
    environment="dev",
    auto_instrument=True,
    exporters=[{"type": "jsonl", "path": "./logs/agents.jsonl"}],
)

# Run your normal OpenAI Agents SDK application here.

shutdown()
```

For tracing-style integration, the package also provides:

```python
from senda_argus_hooks.integrations.openai_agents import SendaArgusOpenAIAgentsProcessor
```

The processor is designed to convert agent run, tool, handoff, and LLM spans into normalized Senda-Argus events where supported by the installed OpenAI Agents SDK version.

### LangChain Callback Handler

LangChain integration is experimental and uses a callback handler.

```python
from senda_argus_hooks import register, shutdown
from senda_argus_hooks.integrations import SendaArgusCallbackHandler

register(
    project="langchain-app",
    environment="dev",
    exporters=[{"type": "jsonl", "path": "./logs/langchain.jsonl"}],
)

handler = SendaArgusCallbackHandler()

# Pass handler to LangChain callbacks where supported by your chain, tool, model, or agent.
# Example:
# result = chain.invoke(input_data, config={"callbacks": [handler]})

shutdown()
```

Typical events include:

* `llm.request.started`
* `llm.request`
* `llm.error`
* `tool_call.requested`
* `tool_call.completed`
* `tool_call.failed`
* `agent.step.started`
* `agent.step.completed`
* `agent.decision`
* `agent.run.completed`

### LangGraph Stream Wrapper

LangGraph integration is experimental and uses stream wrappers.

```python
from senda_argus_hooks import register, shutdown
from senda_argus_hooks.integrations import stream_with_argus

register(
    project="langgraph-app",
    environment="dev",
    exporters=[{"type": "jsonl", "path": "./logs/langgraph.jsonl"}],
)

# for chunk in stream_with_argus(graph, input_data, stream_mode="updates"):
#     print(chunk)

shutdown()
```

Async usage:

```python
from senda_argus_hooks.integrations import astream_with_argus

# async for chunk in astream_with_argus(graph, input_data, stream_mode="updates"):
#     print(chunk)
```

Typical events include:

* `agent.run.started`
* `agent.step.completed`
* `agent.run.completed`
* `agent.run.failed`

### LlamaIndex / RAG instrumentation

LlamaIndex / RAG integration is experimental. The recommended v0.4.0 usage is to enable RAG instrumentation once from `register()`.

This instruments only the component instances you pass in. It does not globally monkey patch LlamaIndex or other RAG frameworks.

```python
from senda_argus_hooks import register, shutdown

register(
    project="rag-app",
    environment="dev",
    exporters=[{"type": "jsonl", "path": "./logs/rag.jsonl"}],
    capture_arguments=False,
    capture_result=False,
    redact=True,
    rag={
        "framework": "llamaindex",
        "retriever": retriever,
        "embed_model": embed_model,
        "query_engine": query_engine,
        "retriever_type": "vector",
        "index_name": "security_knowledge_base",
        "vector_store": "faiss",
        "top_k": 5,
        "provider": "local",
    },
)

# Use your existing RAG code normally.
# The passed component instances are instrumented.
result = retriever.retrieve("CVE-2024-3094")
vector = embed_model.get_text_embedding("CVE-2024-3094")
answer = query_engine.query("CVE-2024-3094")

shutdown()
```

If you prefer to keep registration and RAG instrumentation separate, use `instrument_rag()`.

```python
from senda_argus_hooks import register, shutdown
from senda_argus_hooks.integrations import instrument_rag

register(
    project="rag-app",
    environment="dev",
    exporters=[{"type": "jsonl", "path": "./logs/rag.jsonl"}],
    capture_arguments=False,
    capture_result=False,
    redact=True,
)

instrument_rag(
    framework="llamaindex",
    retriever=retriever,
    embed_model=embed_model,
    query_engine=query_engine,
    retriever_type="vector",
    index_name="security_knowledge_base",
    vector_store="faiss",
    top_k=5,
    provider="local",
)

answer = query_engine.query("CVE-2024-3094")

shutdown()
```

Lower-level wrapper helpers are also available when you want to instrument a single operation explicitly.

```python
from senda_argus_hooks.integrations import (
    embed_text_with_argus,
    query_with_argus,
    retrieve_with_argus,
)

result = retrieve_with_argus(
    retriever,
    "CVE-2024-3094",
    retriever_type="vector",
    index_name="security_knowledge_base",
    vector_store="faiss",
    top_k=5,
)
vector = embed_text_with_argus(embed_model, "CVE-2024-3094")
answer = query_with_argus(query_engine, "CVE-2024-3094")
```

Typical events include:

* `retrieval.requested`
* `retrieval.completed`
* `retrieval.failed`
* `embedding.requested`
* `embedding.completed`
* `embedding.failed`
* `rag.query.started`
* `rag.query.completed`
* `rag.query.failed`

For callback-style usage, the package also provides:

```python
from senda_argus_hooks.integrations import SendaArgusLlamaIndexCallbackHandler
```

### OpenAI Realtime voice sessions

`register(auto_instrument=True)` wraps the realtime connection of the OpenAI SDK, both `openai.resources.realtime.realtime` and the older `openai.resources.beta.realtime.realtime`, and the realtime model of the OpenAI Agents SDK. Disable it with `instrument_openai_realtime=False` or `SENDA_ARGUS_INSTRUMENT_OPENAI_REALTIME=false`. The session is mapped onto existing events, so the current Argus rules apply without new event types:

| Session event | Emitted event |
| --- | --- |
| `session.update` instructions and persona | `llm.request` with instruction digests |
| `response.create` instructions, a per-response override | `llm.request` with instruction digests |
| `conversation.item.create` or `response.create` input with a system message | `llm.request` with instruction digests |
| `conversation.item.input_audio_transcription.completed` | `llm.request` with the transcript in the input field and a redacted `input_scan` |
| `response.function_call_arguments.done` | `tool_call.requested` and `agent.decision` |
| `conversation.item.create` with `function_call_output` | `tool_call.completed` |
| provider-run `mcp_call` item | `mcp.tool_call.completed` |
| Agents SDK handoff | `agent.decision` with `decision_kind: handoff` |

Each confirmed utterance starts a turn, and the tool calls that follow share its `turn_id`. One session is one `run_id`. Raw audio from `input_audio_buffer.append` and `response.output_audio.delta` is never read into an event.

When the session does not enable transcription, a local transcriber can be plugged in. It runs inside the process and does not connect out:

```python
from senda_argus_hooks.core.local_transcription import faster_whisper_transcriber
from senda_argus_hooks.instrumentors.openai_realtime import set_local_transcriber

# The directory must exist locally. A model name is refused, so nothing is downloaded.
set_local_transcriber(faster_whisper_transcriber("/models/whisper-small-ct2", weights_sha256="sha256:..."))
```

`faster-whisper` is an optional dependency, installed with the `voice-local` extra.

## Exporters

### JSONL exporter

```python
register(
    project="example-agent",
    exporters=[{"type": "jsonl", "path": "./logs/events.jsonl"}],
)
```

### stdout exporter

```python
register(
    project="example-agent",
    exporters=[{"type": "stdout"}],
)
```

### null exporter

```python
register(
    project="example-agent",
    exporters=[{"type": "null"}],
)
```

### Parquet exporter

```python
register(
    project="example-agent",
    exporters=[{"type": "parquet", "dir": "./logs/parquet"}],
)
```

Parquet support requires the `parquet` extra.

```bash
python -m pip install -e ".[parquet]"
```

## Argus が判定できない時の扱い

Argus の送出器を設定した処理では、エージェントの行動を実行する前に、Argus が新しい判定を行えるかを確認する。
判定できない時は、理由の符号ごとに決めた扱いに従い、黙って許可しない。

理由の符号:

| 符号 | 意味 | 既定の扱い |
| --- | --- | --- |
| `actions_exhausted` | 判定に使う Actions が不足している | `block` |
| `quota_unknown` | 残量の照会先へ届かず、残量が分からない | `hold` |
| `read_only` | 組織が閲覧専用になっている | `block` |
| `argus_unavailable` | Argus に届かない、または Argus が応答しない | `pass` |

扱い:

- `block`: 行動を実行せず、`senda_argus_hooks.core.unjudged.UnjudgedActionBlocked` を投げる。例外は `reason_code` と `action` を属性に持つ。
- `hold`: 判定ができるようになるまで照会を繰り返して待つ。できるようになれば通常どおり実行し、上限に達したら `block` と同じく止める。
- `pass`: 警告のログを出して実行する。実行の記録には `unjudged`、`unjudged_reason`、`unjudged_action` を載せる。

いずれの扱いでも、判定を省いたときは種別 `argus.unjudged` の記録を送出のキューへ積む。本文は理由の符号、扱い、時刻、ツールの名前のダイジェストだけで、プロンプトや引数の本文は載せない。

確認を入れている場所は、MCP の Python のクライアントの `ClientSession.call_tool`、SDK の `MockMCPClient.call_tool`、`audit.mcp_tool_call` で囲んだ処理である。

設定:

| 環境変数 | 内容 | 既定の値 |
| --- | --- | --- |
| `SENDA_ARGUS_UNJUDGED_POLICY` | `reason=action,reason=action` の形で符号ごとの扱いを書く。知らない符号と扱いの項目は警告して捨て、他の項目は活かす | 上の表の既定の扱い |
| `SENDA_ARGUS_UNJUDGED_HOLD_SECONDS` | `hold` で待つ秒数の上限 | `30` |
| `SENDA_ARGUS_UNJUDGED_GUARD` | `off` で確認を無効にする。無効にした時は起動時に 1 回警告する | 有効 |

```bash
export SENDA_ARGUS_UNJUDGED_POLICY="quota_unknown=block,argus_unavailable=hold"
export SENDA_ARGUS_UNJUDGED_HOLD_SECONDS=60
```

方針の優先の順:

1. Argus が `GET /v1/usage/admission` で返す `unjudged_policy`
2. Argus に届かない時は、最後に受け取った `unjudged_policy`
3. それも無ければ `SENDA_ARGUS_UNJUDGED_POLICY`

照会の結果は応答の `ttl_seconds` の間だけ控える。控えの秒数は 1 以上 300 以下に丸める。照会の扱い:

- 接続の失敗、タイムアウト、5xx は `argus_unavailable` とする。
- 404 は照会を持たない古い Argus として許可し、1 回だけ情報のログを出す。
- 401 と 403 は、拒否の符号が `organization_read_only`、`actions_exhausted`、`quota_unknown` ならその理由とし、組織の停止や鍵の誤りは `argus_unavailable` とする。組織の停止で行動を止めない既存の扱いと揃え、既定では警告と記録を残して実行する。止めるには `argus_unavailable=block` を設定する。

送出の側では、取り込みが `actions_exhausted`、`quota_unknown`、`organization_read_only` を `retryable: false` で返した記録を送り直さず、警告のログに理由を出す。`hold` の 503 は既存の送り直しの経路に乗る。判定を省いて受け付けた 202 は、警告のログに理由を出す。

## Capture and redaction controls

Senda-Argus Hooks can capture or suppress sensitive data.

```python
register(
    project="example-agent",
    capture_prompt=False,
    capture_response=False,
    capture_arguments=True,
    capture_result=False,
    redact=True,
)
```

Common controls:

| Option              | Description                                           |
| ------------------- | ----------------------------------------------------- |
| `capture_prompt`    | Capture LLM prompt or message payloads when supported |
| `capture_response`  | Capture LLM response payloads when supported          |
| `capture_arguments` | Capture MCP, generic tool, retrieval query, and embedding input payloads |
| `capture_result`    | Capture MCP, generic tool, retrieval result, and RAG query results |
| `scan_result`       | On by default. Send a redacted scan text of MCP and generic tool results and of retrieved documents for detection only. Argus does not store it. Env `SENDA_ARGUS_SCAN_RESULT` |
| `scan_arguments`    | On by default. Send a redacted scan text of MCP and generic tool call arguments for detection only. The text still carries argument strings, so set it to false to stop sending them. Argus does not store it. Env `SENDA_ARGUS_SCAN_ARGUMENTS` |
| `scan_input`        | On by default. Send a redacted scan text of voice session transcripts for detection only. Raw audio is never sent. Argus does not store it. Env `SENDA_ARGUS_SCAN_INPUT` |
| `redact`            | Apply redaction to configured sensitive values        |
| `run_environment`   | `production`, `staging`, `test`, or `evaluation`. Sent at the top level of every event. Other values are dropped. Env `SENDA_ARGUS_RUN_ENVIRONMENT` |

When body capture is disabled, hashes are still useful for correlation without storing raw content.

## CLI

The package installs the `senda-hooks` CLI.

```bash
senda-hooks --help
```

### Validate events

```bash
senda-hooks validate ./logs/events.jsonl
```

### Inspect summary

```bash
senda-hooks inspect ./logs/events.jsonl --summary
```

### Show trace

```bash
senda-hooks trace ./logs/events.jsonl --trace-id trace_xxx
```

### Summarize MCP tool usage

```bash
senda-hooks tools ./logs/events.jsonl
```

### Show event statistics

```bash
senda-hooks stats ./logs/events.jsonl
```

### Summarize RAG retrieval and embedding usage

```bash
senda-hooks retrievals ./logs/events.jsonl
```

### Convert JSONL to Parquet

```bash
senda-hooks convert ./logs/events.jsonl --to parquet --out ./logs/parquet
```

## Smoke test

The following test generates one custom event and validates it.

```bash
mkdir -p logs/argus

python - <<'PY'
from senda_argus_hooks import register, shutdown
from senda_argus_hooks.audit import event

register(
    project="release-test",
    environment="dev",
    exporters=[{"type": "jsonl", "path": "logs/argus/events.jsonl"}],
)

event("custom.event", data={"message": "hello"})

shutdown()
PY

senda-hooks validate logs/argus/events.jsonl
senda-hooks inspect logs/argus/events.jsonl --summary
```

Expected output:

```json
{
  "valid": true
}
```

## Hook smoke test

The following test uses built-in mock MCP and PromptOps clients. It does not require external API keys.

```bash
mkdir -p logs/argus
rm -f logs/argus/hook_events.jsonl

python - <<'PY'
from senda_argus_hooks import register, shutdown
from senda_argus_hooks.sdk import MockMCPClient, PromptOpsClient

register(
    project="release-hook-test",
    environment="dev",
    auto_instrument=True,
    exporters=[{"type": "jsonl", "path": "logs/argus/hook_events.jsonl"}],
    capture_arguments=True,
    capture_result=True,
    redact=True,
)

mcp = MockMCPClient(
    {"lookup": lambda query: {"ok": True, "query": query}},
    server="mock_mcp",
)

promptops = PromptOpsClient()

promptops.agent_decision(selected_tool="lookup")
mcp.call_tool("lookup", {"query": "CVE-2024-3094"}, capability="vulnerability_intelligence")
promptops.run_completed(status="success")

shutdown()
PY

senda-hooks validate logs/argus/hook_events.jsonl
senda-hooks inspect logs/argus/hook_events.jsonl --summary
senda-hooks stats logs/argus/hook_events.jsonl
senda-hooks tools logs/argus/hook_events.jsonl
```

Expected event types:

```text
agent.decision
mcp.tool_call.requested
mcp.tool_call.completed
promptops.run.completed
```

## Real SDK smoke test status

The following smoke tests were verified in a clean virtual environment.

| Target | Result | Verified events |
|---|---|---|
| OpenAI Agents SDK | Passed with invalid API key error-path test | `agent.run.started`, `agent.run.failed` |
| LangChain | Passed with real `CallbackManager` | `llm.request.started`, `llm.request`, `tool_call.requested`, `tool_call.completed` |
| LangGraph | Passed with real `StateGraph.stream` wrapper | `agent.run.started`, `agent.step.completed`, `agent.run.completed` |
| RAG instrumentation | Passed with `register(..., rag={...})` component instrumentation | `retrieval.requested`, `retrieval.completed`, `embedding.requested`, `embedding.completed`, `rag.query.started`, `rag.query.completed` |
| RAG CLI summary | Passed with `senda-hooks retrievals` | Retriever and embedding summary output |
| Ollama Python SDK | Passed with local Ollama model `argus-qwen25-14b-toolplan:latest` | `llm.request`, `source.sdk=ollama`, `source.operation=Client.chat` |
| Langflow custom component | Passed on macOS arm64 Python 3.12 with Langflow custom component calling Ollama SDK | JSONL `llm.request`; `senda-hooks validate` returned `valid: true` |


## Development

### Run lint

```bash
ruff check .
```

### Run tests

```bash
pytest -q -rs
```

### Build package

```bash
python -m pip install build twine
rm -rf dist build
find . -maxdepth 1 -name "*.egg-info" -exec rm -rf {} +

python -m build
python -m twine check dist/*
```

## Devin sessions and audit logs

Devin runs in a cloud VM, so hooks cannot be installed there. `senda-argus devin-collect` pulls
sessions, the messages users sent to them, and (optionally) organization audit logs through the
Devin API v3 and sends them to Argus `/v1/agent-runs/ingest`.

```bash
export DEVIN_API_KEY=...            # service user key with ViewOrgSessions
export DEVIN_ORG_ID=org-...
export SENDA_ARGUS_ENDPOINT=https://argus.example.com
export SENDA_ARGUS_API_KEY=...      # collector key bound to devin:<org>
# export SENDA_ARGUS_DEVIN_AUDIT_LOGS=1   # needs ViewAccountAuditLogs (enterprise)
senda-argus devin-collect --interval 60
```

- A session start becomes `agent.run.started`, its end `agent.run.completed` or `agent.run.failed`.
  `run_id` is the Devin session id. The end event carries `exclusive_windows`, the time ranges in
  which no other session of the organization was running. Argus attaches relay calls of the same
  organization to the session only inside these ranges.
- A message a user sent to a session becomes `llm.request` with the same instruction digests as the
  other instrumentors. The text is sent only with `SENDA_ARGUS_CAPTURE_PROMPT=1`, after redaction.
- An audit log record becomes `agent.step.completed` in the run `devin-audit:<org>:<date>`. MCP server
  configuration records carry `configured_mcp_server`, which Argus lists as unobserved.
- Event ids are derived from Devin ids, and the pull position advances only after Argus accepted the
  batch, so the same session or record is not sent twice.
- The API key is read from the environment and is not written to events or state.

## Pre-install MCP server scan

`senda-argus scan-mcp` reads the MCP server definitions on this machine, scans them statically, and
prints or sends one result per server to Argus `POST /v1/install-scans`.

```bash
# Print what would be sent. Nothing is sent and no server is started.
senda-argus scan-mcp

# Scan pre-fetched tools/list JSON with mcp-scanner (YARA only) and send the results.
export SENDA_ARGUS_ENDPOINT=https://argus.example.com
export SENDA_ARGUS_API_KEY=...      # collector key
senda-argus scan-mcp --tools-json github=./github-tools.json --send
```

Where definitions are read from:

- The locations come from the same product table that `hooks-install` uses (`mcp_sources` in
  `INSTALLS`, `cli/agent_hooks_install.py`). Files are only read, never written. Files in the current
  directory are read from that directory only; parent directories are not searched.

| Product | Files and key |
|---|---|
| Claude Code | `~/.claude.json` top-level `mcpServers` (scope `user`) and `projects.<path>.mcpServers` (scope `project:<path>`); `./.mcp.json` `mcpServers` (scope `cwd`) |
| Claude Desktop | macOS `~/Library/Application Support/Claude/claude_desktop_config.json` `mcpServers` |
| Cursor | `~/.cursor/mcp.json` and `./.cursor/mcp.json` `mcpServers` |
| Windsurf | `~/.config/devin/mcp_config.json` and `~/.codeium/windsurf/mcp_config.json` `mcpServers` (`serverUrl` or `url` for remote) |
| VS Code | `./.vscode/mcp.json` `servers` |
| Cline | `~/.cline/data/settings/cline_mcp_settings.json` `mcpServers` |
| Codex CLI | `~/.codex/config.toml` `[mcp_servers.<name>]` (needs Python 3.11 or later for `tomllib`) |
| Gemini CLI | `settings.json` `mcpServers` (user and managed) |
| Crush | `crush.json` `mcp` |

- Not read by decision, listed under `refused_products` with the reason. This does not change the
  exit code:
  - Claude Desktop on Linux (only when the OS has no documented location), VS Code user-profile
    `mcp.json`, and the Cline IDE extension settings: the absolute location is not written in the
    official documentation.
  - Copilot CLI, Qwen Code, Kiro, Amazon Q Developer CLI, Factory Droid, Goose, Augment Code, Junie
    CLI, and Antigravity: no MCP location is registered in the table.
- Read failures, listed under `unreadable_products` with the reason, make the exit code 1: a file over
  4 MiB, no permission, a file that is not a regular file (FIFO, device), a symlink loop, a file that
  is not valid JSON or TOML (for example JSON with comments), and a file whose root or intermediate
  value (for example `mcp_servers` or `projects.<path>`) is not an object. A missing key is not a
  failure.
- A definition whose `type` is not a string, or that fails unexpectedly, becomes an error item with
  the reason (only the exception class name); the other servers are still processed.
- Servers with the same name are separate items when they come from different products, files, or
  Claude Code projects.
- The scanned list and the list of configured servers come from the same reader, so the number of
  items equals `servers_read`. Definitions that cannot be turned into a server (both `command` and
  `url`, unknown type, too many arguments) are listed with a reason and make the exit code 1.

What the command does by default:

- It never starts a stdio server and never connects to a remote server.
- It calls the external `mcp-scanner` only for servers given with `--tools-json NAME=PATH` (an MCP
  `tools/list` result or the bare tools array), as
  `mcp-scanner --analyzers yara --format raw static --tools <file>`. The LLM and VirusTotal analyzers
  are never selected, because they send descriptions and hashes outside.
- `NAME` is the server name, `product:name`, or `product:scope:name`. Scope is `user`, `managed`,
  `cwd` (a file in the current directory), or `project:<path>` (a Claude Code project in
  `~/.claude.json`), for example `claude_code:project:/work/app:github=./tools.json`.
  `--tools-json` is split at the last `=`, so `NAME` may contain `=` (a project path can) and `PATH`
  must not.
  Each server uses the most specific `NAME` that matches it. A `NAME` used by servers with different
  commands or packages, a `NAME` used by no server, or tools JSON over the Argus limits (256 tools,
  16384 bytes per tool, 262144 bytes in total) is an error, and nothing is scanned.
- A server without tools JSON, or when `mcp-scanner` is missing, fails, or prints non-JSON, is sent as
  unscanned with `analyzer_disabled`. A scanner timeout (`--timeout`, default 120 s) is sent as
  `timeout`. Scanner output over 16 MiB stops the scanner and is sent as `analyzer_disabled`. None of
  these is reported as clean. `mcp-scanner` is not installed automatically.
- Sending happens only with `--send`. `--dry-run` always prints and never sends. The endpoint and key
  are the existing `SENDA_ARGUS_ENDPOINT`, `SENDA_ARGUS_API_KEY`, and `SENDA_ARGUS_TIMEOUT`.
- A rejection by Argus (for example 422 when the scanner output format differs) is printed with the
  status and makes the exit code 1.

What is sent per server:

- stdio: `name`, `command`, `args`, the package name and version when the launch is `npx`/`bunx`,
  `uvx`/`uv tool run`, or `pipx run`, and the sha256 of a local file when the command is a file path,
  `node`/`python` runs a script file, or `uv run` runs a `.py` file. Relative script paths are resolved
  only against the definition's `cwd` or `uv --directory`. An unknown flag before the package leaves
  the package out instead of guessing. No hash is sent when it cannot be computed or the file is over
  256 MiB.
- A server whose name, package, version, URL, command, or arguments exceed the Argus limits is not
  sent; it is listed with the reason and the exit code is 1.
- remote: `name` and the URL normalized without user info, query, or fragment. A remote URL with a
  path segment that looks like a secret (for example a key embedded in the path) is not sent and
  becomes an error item, because replacing the segment would change the artifact key Argus computes.
- The `mcp-scanner` report and the tools JSON, only when the scan ran.

What is never sent or printed:

- `env` values and `headers` values. Only their key names are printed (`env_keys`, `header_keys`).
- Secrets inside `args` and `command`: values of `name=value` or `name: value` whose name looks like a
  secret (token, key, password, auth, cookie, header, ...), the argument after such a flag
  (`--token VALUE`), known token shapes (GitHub, GitLab, Slack, OpenAI, AWS, Google, npm, PyPI,
  Hugging Face, JWT, `Bearer`/`Basic`), hex strings of 32 or more characters, UUIDs, strings of 20 or
  more characters that mix upper case, lower case, and digits, and long opaque random strings. They
  are replaced with `<redacted>`. URLs in arguments, including the value of `name=URL`, keep the host
  and the path segments that do not look like secrets; user info anywhere in the argument and the
  query are replaced. An argument is also split at `;`, `&`, and spaces (connection strings such as
  `Server=x;Password=...`, command strings such as `node s.js --api-key ...`), and the whole argument
  is replaced when any piece looks like a secret. A JSON argument keeps its shape, with secret
  keys and secret-looking values replaced; a JSON argument that does not parse is replaced whole.
- The artifact key: Argus computes it from the fields above.

## Test coverage

The test suite covers:

* event schema validation
* JSONL exporter
* Parquet exporter
* redaction
* CLI commands
* identity generation

  * `agent_id`
  * `purpose_id`
  * `mcp_profile_id`
* optional SDK behavior when SDKs are not installed
* fake OpenAI SDK hook behavior
* fake Anthropic SDK hook behavior
* fake LiteLLM hook behavior
* fake MCP Python SDK hook behavior
* fake OpenAI Agents SDK integration behavior
* fake LangChain callback handler behavior
* fake LangGraph stream wrapper behavior
* fake LlamaIndex retrieval, embedding, query, and callback-style helper behavior
* generic `tool_call.*` events for non-MCP tools
* generic `retrieval.*`, `embedding.*`, and `rag.query.*` events for RAG flows
* PromptOps and built-in mock runtime events
* fake Ollama Python SDK hook behavior

Tests do not require external API keys.

The v0.5.0 test suite is expected to pass with:

```text
31 passed, 2 skipped
```

## Release verification

Before publishing a release, run:

```bash
ruff check .
pytest -q -rs
python -m build
python -m twine check dist/*
```

A clean virtual environment smoke test is also recommended:

```bash
cd /tmp
rm -rf senda_argus_hooks_release_test
mkdir senda_argus_hooks_release_test
cd senda_argus_hooks_release_test

python3 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip
python -m pip install /path/to/senda_argus_hooks-0.5.0-py3-none-any.whl

senda-hooks --help
```

Then run the smoke tests above.

### macOS Langflow + Ollama verification

For Langflow verification on Apple Silicon macOS, use an arm64 Python environment. Mixing Intel/Rosetta Homebrew under `/usr/local` with arm64 Command Line Tools can cause native dependency build failures for packages such as `bottleneck` or `fastparquet`.

Recommended environment checks:

```bash
uname -m
which brew
brew --prefix
python -c "import platform, sys; print(platform.machine()); print(sys.executable)"
clang --version
```

Expected values on Apple Silicon:

```text
arm64
/opt/homebrew/bin/brew
/opt/homebrew
arm64
Apple clang ... Target: arm64-apple-darwin...
```

Install and run Langflow verification:

```bash
cd /tmp
rm -rf senda-argus-langflow-test
mkdir -p senda-argus-langflow-test
cd senda-argus-langflow-test

/opt/homebrew/bin/python3.12 -m venv .venv
source .venv/bin/activate

python -m pip install --upgrade pip setuptools wheel
python -m pip install -e /path/to/senda_argus_hooks
python -m pip install ollama langflow

mkdir -p components/argus logs
cp /path/to/senda_argus_hooks/examples/langflow/custom_component_senda_argus_register.py \
  components/argus/senda_argus_register.py

export PYTHONPATH="/path/to/senda_argus_hooks/src:$PYTHONPATH"
export LANGFLOW_COMPONENTS_PATH="$PWD/components"
export ARGUS_EXPORT_PATH="$PWD/logs/langflow-events.jsonl"

langflow run --host 127.0.0.1 --port 7860
```

Then create or load a Langflow custom component that calls `ollama.Client.chat(...)` after registering hooks. Validate the result:

```bash
senda-hooks validate ./logs/langflow-events.jsonl
senda-hooks inspect ./logs/langflow-events.jsonl --summary
```

Expected summary for the minimal Ollama SDK smoke test:

```json
{
  "count": 1,
  "event_types": {
    "llm.request": 1
  }
}
```

## Security and privacy notes

Senda-Argus Hooks may observe sensitive runtime data such as prompts, tool arguments, tool results, and model responses.

For production use:

* disable raw prompt capture unless required
* disable raw response capture unless required
* disable raw tool result capture unless required
* enable redaction
* review generated logs before sharing
* avoid committing runtime logs to public repositories
* treat exported events as security-relevant audit data

## What this project does not do

Senda-Argus Hooks does not provide:

* risk scoring
* alerting
* policy enforcement
* blocking or prevention
* dashboard functionality
* SIEM integration
* Argus API upload/export by default

These functions are expected to be implemented by downstream analysis systems.

## Troubleshooting

### `ModuleNotFoundError: rich`

Install the dependency in your current virtual environment.

```bash
python -m pip install rich
```

If this project is used from another application, ensure that the active Python environment is the one used to run that application.

```bash
which python
which pip
python -m pip show rich
```

### No event file is generated

Check that:

* `register()` was called before the SDK or runtime call
* the exporter path is writable
* `shutdown()` was called for short-lived scripts
* the application actually invoked a hooked SDK or runtime method

### `senda-hooks validate` says the file does not exist

Create or locate the event file first.

```bash
ls -l logs/argus/events.jsonl
```

For a quick test, run the smoke test in this README.

### RAG events do not emit retrieval or embedding events

Check that:

* `register(..., rag={...})` or `instrument_rag(...)` was called before using the RAG component instances
* the same retriever, embedding model, or query engine instances passed to instrumentation are the ones used by the application
* the object exposes the expected method, such as `retrieve`, `aretrieve`, `get_text_embedding`, `get_text_embeddings`, `query`, or `aquery`
* `shutdown()` is called for short-lived scripts
* the exporter path is writable

### External SDK hooks do not emit events

External SDK integrations are experimental. SDK internals may change between versions.

Check that:

* the target SDK is installed in the active environment
* `auto_instrument=True` is enabled
* the SDK method being used is one of the hooked methods
* the application imports and registers hooks before creating or using SDK clients

### Langflow event file is empty

If `logs/langflow-events.jsonl` exists but has zero events, check that:

* the Senda-Argus registration component or helper actually ran in the executed flow
* the exporter path is absolute or points to the expected Langflow working directory
* the flow invoked a supported SDK method after registration
* the built-in Langflow node is not bypassing SDK-level hooks by using an internal HTTP client

For Ollama verification, the confirmed path is a Langflow custom component that calls `ollama.Client.chat(...)`.

### Langflow built-in Ollama node does not emit events

The built-in Langflow Ollama node may use an internal HTTP client or framework wrapper rather than the official Ollama Python SDK. In that case, the Ollama SDK instrumentor will not see the request.

Use one of these alternatives:

* call `ollama.chat(...)` or `ollama.Client.chat(...)` from a Langflow custom component
* use OpenAI-compatible Ollama endpoints through a supported OpenAI SDK hook where appropriate
* add a dedicated instrumentor for the specific internal client used by that Langflow component

### macOS native dependency build errors

If `pip install langflow` fails while building packages such as `bottleneck` or `fastparquet`, check for architecture mismatches. On Apple Silicon, avoid mixing `/usr/local` Intel/Rosetta Homebrew with arm64 Command Line Tools.

Useful checks:

```bash
uname -m
which brew
brew --prefix
python -c "import platform, sys; print(platform.machine()); print(sys.executable)"
clang --version
xcode-select -p
```

Expected Apple Silicon values include `/opt/homebrew`, `platform.machine() == "arm64"`, and `clang` targeting `arm64-apple-darwin`.

If Command Line Tools are broken, reinstall them:

```bash
sudo rm -rf /Library/Developer/CommandLineTools
softwareupdate --list
sudo softwareupdate --install "Command Line Tools for Xcode <version from softwareupdate>"
sudo xcode-select --switch /Library/Developer/CommandLineTools
clang --version
```

## License

Apache License 2.0. See [LICENSE](./LICENSE).
