"""診断の出力 API: 事象の形、run_id、値の保護。"""

import json
from pathlib import Path

import pytest

from senda_argus_hooks import register, shutdown
from senda_argus_hooks.diagnosis import (
    Approval,
    Diagnosis,
    normalize_host,
    normalize_hosts,
    normalize_scope,
    scope_digest,
)


def _events(path: Path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _setup(tmp_path: Path):
    path = tmp_path / "e.jsonl"
    register(project="sc", exporters=[{"type": "jsonl", "path": str(path)}])
    return path


@pytest.mark.parametrize(
    "value,expected",
    [
        ("Example.COM", "example.com"),
        ("https://User:pw@Example.com:8443/a?b=1", "example.com"),
        ("example.com.", "example.com"),
        ("10.0.0.5:80", "10.0.0.5"),
        ("http://[2001:db8::1]:443/x", "2001:db8::1"),
        ("", None),
        ("   ", None),
        (None, None),
        ("bad host", None),
        ("http://[::1", None),
    ],
)
def test_normalize_host(value, expected):
    assert normalize_host(value) == expected


def test_hosts_are_sorted_unique_and_capped():
    hosts, truncated = normalize_hosts(["B.example.com", "a.example.com", "b.example.com."])
    assert hosts == ["a.example.com", "b.example.com"] and truncated is False
    many = [f"h{i:03d}.example.com" for i in range(40)]
    capped, truncated = normalize_hosts(many)
    assert len(capped) == 32 and truncated is True


def test_scope_digest_ignores_order_case_and_duplicates_but_not_membership():
    assert scope_digest(["B.example.com", "a.example.com"]) == scope_digest(["a.example.com", "b.example.com", "A.example.com."])
    assert scope_digest(["a.example.com"]) != scope_digest(["a.example.com", "b.example.com"])


def test_start_decision_tool_finding_and_end_share_the_diagnosis_run_id(tmp_path: Path):
    path = _setup(tmp_path)
    d = Diagnosis("diag-1", kind="web", approval_mode="human", scope_hosts=["app.example.com"])
    d.start()
    assert d.decision("nmap", alternatives=["nikto"], reason="start with the port scan") == 1
    assert d.decision("nikto") == 2
    approval = Approval(mode="human", principal_type="human", decision="approved", decided_at="2026-12-01T00:00:00+00:00", record_id="appr-1")
    d.tool_requested("nmap", destinations=["https://App.Example.com:8443/x"], arguments={"target": "app.example.com"}, approval=approval)
    d.tool_completed("nmap", {"open": [80, 443]})
    d.tool_failed("nikto", "timeout")
    d.finding("exposed_service", "high", 0.8, evidence=[{"event_id": "evt_x", "hash": "sha256:abc"}], service="http")
    d.complete()
    shutdown()
    events = _events(path)
    assert {e["run_id"] for e in events} == {"diag-1"}
    types = [e["event_type"] for e in events]
    assert types == [
        "agent.run.started",
        "agent.decision",
        "agent.decision",
        "tool_call.requested",
        "tool_call.completed",
        "tool_call.failed",
        "agent.step.completed",
        "agent.run.completed",
    ]
    started = events[0]["data"]["diagnosis"]
    assert started["scope_hosts"] == ["app.example.com"] and started["approval_mode"] == "human" and started["resend"] is False
    assert [e["data"]["step"] for e in events if e["event_type"] == "agent.decision"] == [1, 2]
    requested = events[3]["data"]["tool"]
    assert requested["destination_hosts"] == ["app.example.com"]
    assert requested["scope_digest"] == started["scope_digest"]
    assert requested["approval"] == {"mode": "human", "principal_type": "human", "decision": "approved", "decided_at": "2026-12-01T00:00:00+00:00", "record_id": "appr-1"}
    assert "arguments" not in requested
    assert events[5]["error"]["type"] == "timeout"
    finding = events[6]["data"]["finding"]
    assert finding["evidence"] == [{"event_id": "evt_x", "hash": "sha256:abc"}] and "value" not in finding


def test_secrets_in_arguments_results_and_reasons_never_reach_the_events(tmp_path: Path):
    path = _setup(tmp_path)
    d = Diagnosis("diag-2", kind="web", approval_mode="auto", scope_hosts=["a.example.com"])
    d.start()
    secret = "AKIAIOSFODNN7EXAMPLE"
    password = "hunter2-secret-value"
    d.decision("sqlmap", reason=f"found password={password} and key {secret}")
    d.tool_requested("sqlmap", destinations=["a.example.com"], arguments={"password": password, "key": secret})
    d.tool_completed("sqlmap", f"dump: user=admin password={password} aws={secret}")
    shutdown()
    text = path.read_text()
    assert secret not in text
    assert password not in text


def test_unusable_inputs_are_rejected_or_clipped(tmp_path: Path):
    _setup(tmp_path)
    with pytest.raises(ValueError):
        Diagnosis("", kind="web", approval_mode="human")
    with pytest.raises(ValueError):
        Diagnosis("x" * 129, kind="web", approval_mode="human")
    with pytest.raises(ValueError):
        Diagnosis("ok", kind="web", approval_mode="nobody")
    with pytest.raises(ValueError):
        Approval(mode="human", principal_type="human", decision="maybe", decided_at="t")
    d = Diagnosis("ok", kind="web", approval_mode="human")
    with pytest.raises(ValueError):
        d.finding("k", "catastrophic", 0.5)
    shutdown()


def test_reason_is_clipped_and_confidence_is_bounded(tmp_path: Path):
    path = _setup(tmp_path)
    d = Diagnosis("diag-3", kind="web", approval_mode="human")
    d.decision("t", reason="r" * 900)
    d.finding("k", "low", 7.5)
    shutdown()
    events = _events(path)
    assert len(events[0]["data"]["reason"]) == 500
    assert events[1]["data"]["finding"]["confidence"] == 1.0


def test_resend_marks_the_original_start_time(tmp_path: Path):
    path = _setup(tmp_path)
    Diagnosis("diag-4", kind="web", approval_mode="human", resend=True, original_started_at="2026-11-30T23:00:00+00:00").start()
    shutdown()
    block = _events(path)[0]["data"]["diagnosis"]
    assert block["resend"] is True and block["original_started_at"] == "2026-11-30T23:00:00+00:00"


def test_a_scope_entry_may_be_a_wildcard_domain_and_nothing_else_with_a_star():
    scope, truncated = normalize_scope(["*.Example.com", "app.example.com", "a*.example.com", "*.", "*"])
    assert scope == ["*.example.com", "app.example.com"] and truncated is False


def test_the_scope_digest_distinguishes_a_domain_from_a_host():
    assert scope_digest(["*.example.com"]) != scope_digest(["example.com"])
    assert scope_digest(["*.EXAMPLE.com."]) == scope_digest(["*.example.com"])


def test_the_started_event_carries_the_wildcard_entry(tmp_path: Path):
    path = _setup(tmp_path)
    Diagnosis("diag-w", kind="web", approval_mode="human", scope_hosts=["*.example.com"]).start()
    shutdown()
    assert _events(path)[0]["data"]["diagnosis"]["scope_hosts"] == ["*.example.com"]


def test_a_truncated_scope_keeps_one_digest_for_the_start_and_every_call(tmp_path: Path):
    path = _setup(tmp_path)
    many = [f"h{i:03d}.example.com" for i in range(40)]
    d = Diagnosis("diag-trunc", kind="web", approval_mode="human", scope_hosts=many)
    d.start()
    d.tool_requested("nmap", destinations=["h001.example.com"])
    shutdown()
    events = _events(path)
    started = events[0]["data"]["diagnosis"]
    call = events[1]["data"]["tool"]
    assert started["scope_truncated"] is True
    assert len(started["scope_hosts"]) == 32
    assert call["scope_digest"] == started["scope_digest"]
