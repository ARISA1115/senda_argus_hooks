"""Security Console の記録の取り込み: 実行の識別子の受け渡しと LLM の接続先のホスト名。"""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from senda_argus_hooks import register, shutdown
from senda_argus_hooks.integrations.langchain import (
    SendaArgusCallbackHandler,
    _endpoint_host,
)


def _events(path: Path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


@pytest.mark.parametrize(
    "serialized,kwargs,expected",
    [
        ({"kwargs": {"base_url": "http://Ollama.Internal:11434/v1"}}, {}, "ollama.internal"),
        ({"kwargs": {"openai_api_base": "https://api.example.com/v1"}}, {}, "api.example.com"),
        ({"kwargs": {"base_url": "https://user:secret@llm.example.com/path?k=v"}}, {}, "llm.example.com"),
        ({"kwargs": {"base_url": "llm.example.com:8080"}}, {}, "llm.example.com"),
        ({"kwargs": {"base_url": "https://llm.example.com./"}}, {}, "llm.example.com"),
        ({}, {"invocation_params": {"base_url": "https://inv.example.com"}}, "inv.example.com"),
        ({"kwargs": {"base_url": "https://ser.example.com"}}, {"invocation_params": {"base_url": "https://inv.example.com"}}, "inv.example.com"),
        ({"kwargs": {"base_url": ""}}, {}, None),
        ({"kwargs": {"model": "x"}}, {}, None),
        ({"kwargs": {"base_url": "http://[::1"}}, {}, None),
        (None, {}, None),
    ],
)
def test_endpoint_host_takes_only_the_lowercase_host(serialized, kwargs, expected):
    assert _endpoint_host(serialized, kwargs) == expected


def test_llm_events_carry_endpoint_host_and_never_the_credentials(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    register(project="t", exporters=[{"type": "jsonl", "path": str(path)}])
    handler = SendaArgusCallbackHandler()
    serialized = {"kwargs": {"base_url": "https://user:secret@Llm.Example.com:9/v1?k=v", "model": "m"}}
    handler.on_chat_model_start(serialized, [[]], run_id="r1")
    handler.on_llm_end({"generations": ["x"]}, run_id="r1")
    handler.on_chat_model_start(serialized, [[]], run_id="r2")
    handler.on_llm_error(RuntimeError("boom"), run_id="r2")
    shutdown()
    events = _events(path)
    ok = next(e for e in events if e["event_type"] == "llm.request")
    err = next(e for e in events if e["event_type"] == "llm.error")
    assert ok["data"]["llm"]["endpoint_host"] == "llm.example.com"
    assert err["data"]["llm"]["endpoint_host"] == "llm.example.com"
    assert "secret" not in path.read_text()
    assert ":9" not in json.dumps(ok["data"]["llm"]["endpoint_host"])


def test_llm_event_without_a_readable_endpoint_has_no_host_field(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    register(project="t", exporters=[{"type": "jsonl", "path": str(path)}])
    handler = SendaArgusCallbackHandler()
    handler.on_chat_model_start({"kwargs": {"model": "m"}}, [[]], run_id="r1")
    handler.on_llm_end({"generations": ["x"]}, run_id="r1")
    shutdown()
    ok = next(e for e in _events(path) if e["event_type"] == "llm.request")
    assert "endpoint_host" not in ok["data"]["llm"]


def test_endpoint_host_memory_is_released_after_end(tmp_path: Path):
    path = tmp_path / "events.jsonl"
    register(project="t", exporters=[{"type": "jsonl", "path": str(path)}])
    handler = SendaArgusCallbackHandler()
    handler.on_chat_model_start({"kwargs": {"base_url": "https://a.example.com"}}, [[]], run_id="r1")
    handler.on_llm_end({"generations": ["x"]}, run_id="r1")
    handler.on_chat_model_start({"kwargs": {"base_url": "https://a.example.com"}}, [[]], run_id="r2")
    handler.on_llm_error(RuntimeError("x"), run_id="r2")
    shutdown()
    assert handler._endpoint_hosts == {}


_CHILD = """
import json, sys
from senda_argus_hooks import register, shutdown
from senda_argus_hooks.core.runtime import emit_event
register(project="t", exporters=[{"type": "jsonl", "path": sys.argv[1]}], **({"run_id": sys.argv[2]} if len(sys.argv) > 2 else {}))
emit_event("llm.request", source={"component": "t"}, data={"llm": {}}, status="success")
shutdown()
"""


def _child(path: Path, env_run_id, arg_run_id=None) -> str:
    env = {k: v for k, v in os.environ.items() if k != "SENDA_ARGUS_RUN_ID"}
    if env_run_id is not None:
        env["SENDA_ARGUS_RUN_ID"] = env_run_id
    args = [sys.executable, "-c", _CHILD, str(path)] + ([arg_run_id] if arg_run_id else [])
    subprocess.run(args, check=True, env=env, cwd=path.parent)
    return _events(path)[-1]["run_id"]


def test_run_id_is_shared_across_processes_through_the_environment(tmp_path: Path):
    a = _child(tmp_path / "a.jsonl", "diag-1")
    b = _child(tmp_path / "b.jsonl", "diag-1")
    assert a == b == "diag-1"


def test_explicit_run_id_argument_wins_over_the_environment(tmp_path: Path):
    assert _child(tmp_path / "c.jsonl", "diag-env", "diag-arg") == "diag-arg"


@pytest.mark.parametrize("bad", ["", "   ", "x" * 129, "a\nb", "a\x7fb"])
def test_unusable_environment_run_id_falls_back_to_per_process(tmp_path: Path, bad):
    first = _child(tmp_path / "d.jsonl", bad)
    second = _child(tmp_path / "e.jsonl", bad)
    assert first != bad and second != bad
    assert first != second


def test_without_the_environment_each_process_has_its_own_run_id(tmp_path: Path):
    assert _child(tmp_path / "f.jsonl", None) != _child(tmp_path / "g.jsonl", None)
