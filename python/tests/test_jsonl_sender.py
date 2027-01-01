"""JSONL の送信: 順序、位置、400 の隔離、止まって再開しても欠落も重複も出ない。"""

import json
from pathlib import Path

import pytest

from senda_argus_hooks.collectors.jsonl_sender import (
    BATCH_SIZE,
    MAX_LINE_BYTES,
    SEND_TIMEOUT_SECONDS,
    JsonlSender,
    MixedTenantError,
    normalize_endpoint,
    send_timeout_seconds,
)


class Receiver:
    """送り先の模擬。拒否する event_id と、止まる回数を指定できる。"""

    def __init__(self, reject_ids=(), fail_calls=()):
        self.received: list[dict] = []
        self.calls = 0
        self.status: int | None = None
        self.reject_ids = set(reject_ids)
        self.fail_calls = set(fail_calls)

    def send(self, events):
        self.calls += 1
        if self.calls in self.fail_calls:
            self.status = 503
            return False
        if any(e.get("event_id") in self.reject_ids for e in events):
            self.status = 400
            return False
        self.status = 200
        self.received.extend(events)
        return True

    def last_status(self):
        return self.status

    def ids(self):
        return [e["event_id"] for e in self.received]


def ev(i, event_type="llm.request", ts=None, run="run_a", **extra):
    base = {"event_id": f"e{i}", "event_type": event_type, "run_id": run, "timestamp": ts or f"2026-12-01T00:00:{i:02d}+00:00"}
    base.update(extra)
    return base


def write(path: Path, events):
    path.write_text("".join(json.dumps(e) + "\n" for e in events), encoding="utf-8")


def sender(tmp_path, rx, **kw):
    return JsonlSender(rx.send, rx.last_status, state_path=tmp_path / "state.json", quarantine_path=tmp_path / "q.jsonl", **kw)


def test_sends_every_line_unchanged_and_nothing_on_the_second_run(tmp_path):
    src = tmp_path / "a.jsonl"
    events = [ev(i) for i in range(5)]
    write(src, events)
    rx = Receiver()
    s = sender(tmp_path, rx)
    result = s.run_once([src])
    assert result.sent == 5 and result.quarantined == 0 and result.failed == 0
    assert rx.received == events
    again = sender(tmp_path, rx).run_once([src])
    assert again.sent == 0 and len(rx.received) == 5


def test_run_started_goes_first_even_when_other_events_are_older_and_in_another_file(tmp_path):
    (tmp_path / "in").mkdir()
    write(tmp_path / "in" / "llm.jsonl", [ev(1, ts="2026-12-01T00:00:01+00:00"), ev(2, ts="2026-12-01T00:00:02+00:00")])
    write(tmp_path / "in" / "mcp.jsonl", [ev(9, "agent.run.started", ts="2026-12-01T00:00:05+00:00"), ev(3, ts="2026-12-01T00:00:03+00:00")])
    rx = Receiver()
    sender(tmp_path, rx, batch_size=2).run_once([tmp_path / "in"])
    assert rx.ids()[0] == "e9"
    assert sorted(rx.ids()) == ["e1", "e2", "e3", "e9"]
    assert rx.ids()[1:] == ["e1", "e2", "e3"]


def test_a_rejected_line_is_isolated_and_the_rest_is_saved(tmp_path):
    src = tmp_path / "a.jsonl"
    write(src, [ev(i) for i in range(9)])
    rx = Receiver(reject_ids={"e4"})
    result = sender(tmp_path, rx, batch_size=9).run_once([src])
    assert result.quarantined == 1 and result.sent == 8 and result.failed == 0
    assert sorted(rx.ids()) == sorted(f"e{i}" for i in range(9) if i != 4)
    quarantined = [json.loads(line) for line in (tmp_path / "q.jsonl").read_text().splitlines()]
    assert len(quarantined) == 1 and "e4" in quarantined[0]["line"] and quarantined[0]["reason"] == "rejected_status_400"
    assert sender(tmp_path, rx).run_once([src]).sent == 0  # 位置は進んでいる


def test_a_transient_failure_stops_without_moving_the_position_and_resumes_without_loss_or_duplicates(tmp_path):
    src = tmp_path / "a.jsonl"
    write(src, [ev(i) for i in range(6)])
    rx = Receiver(fail_calls={2})
    first = sender(tmp_path, rx, batch_size=2).run_once([src])
    assert first.failed == 2 and first.sent == 2
    assert rx.ids() == ["e0", "e1"]
    second = sender(tmp_path, rx, batch_size=2).run_once([src])
    assert second.failed == 0
    assert rx.ids() == [f"e{i}" for i in range(6)]  # 欠落も重複も無い


def test_broken_lines_are_isolated_and_the_position_passes_them(tmp_path):
    src = tmp_path / "a.jsonl"
    big = json.dumps({"event_id": "big", "pad": "x" * (MAX_LINE_BYTES + 10)})
    src.write_text("not json\n[1,2]\n\n" + big + "\n" + json.dumps(ev(1)) + "\n", encoding="utf-8")
    rx = Receiver()
    result = sender(tmp_path, rx).run_once([src])
    assert result.quarantined == 3 and result.sent == 1 and rx.ids() == ["e1"]
    reasons = sorted(json.loads(line)["reason"] for line in (tmp_path / "q.jsonl").read_text().splitlines())
    assert reasons == ["line_too_long", "not_a_json_object", "not_a_json_object"]
    assert sender(tmp_path, rx).run_once([src]).read == 0


@pytest.mark.parametrize("run_id", ["missing", None, "", 7, {"a": 1}, ["r"]])
def test_a_line_without_a_run_id_is_isolated_and_the_rest_is_sent(tmp_path, run_id):
    src = tmp_path / "a.jsonl"
    odd = ev(2)
    if run_id == "missing":
        odd.pop("run_id")
    else:
        odd["run_id"] = run_id
    write(src, [ev(1), odd, ev(3)])
    rx = Receiver()
    result = sender(tmp_path, rx).run_once([src])
    assert result.quarantined == 1 and result.sent == 2 and rx.ids() == ["e1", "e3"]
    isolated = [json.loads(line) for line in (tmp_path / "q.jsonl").read_text().splitlines()]
    assert [item["reason"] for item in isolated] == ["no_run_id"]
    assert sender(tmp_path, rx).run_once([src]).read == 0


def test_a_start_without_a_run_id_is_isolated_once_and_not_sent(tmp_path):
    src = tmp_path / "a.jsonl"
    start = ev(1, event_type="agent.run.started")
    start.pop("run_id")
    write(src, [start, ev(2)])
    rx = Receiver()
    result = sender(tmp_path, rx).run_once([src])
    assert result.quarantined == 1 and rx.ids() == ["e2"]


def test_a_dry_run_counts_a_line_without_a_run_id_and_writes_no_quarantine(tmp_path):
    src = tmp_path / "a.jsonl"
    odd = ev(2)
    odd.pop("run_id")
    write(src, [ev(1), odd])
    rx = Receiver()
    result = sender(tmp_path, rx).run_once([src], dry_run=True)
    assert result.quarantined == 1 and result.read == 1 and rx.calls == 0
    assert not (tmp_path / "q.jsonl").exists()


def test_a_line_being_written_is_read_only_after_it_is_complete(tmp_path):
    src = tmp_path / "a.jsonl"
    complete = json.dumps(ev(1)) + "\n"
    partial = json.dumps(ev(2))
    src.write_text(complete + partial, encoding="utf-8")
    rx = Receiver()
    s = sender(tmp_path, rx)
    assert s.run_once([src]).sent == 1
    with src.open("a", encoding="utf-8") as h:
        h.write("\n")
    assert sender(tmp_path, rx).run_once([src]).sent == 1
    assert rx.ids() == ["e1", "e2"]


def test_dry_run_sends_nothing_keeps_the_position_and_writes_no_quarantine(tmp_path):
    src = tmp_path / "a.jsonl"
    src.write_text("broken\n" + json.dumps(ev(1)) + "\n" + json.dumps(ev(2, "agent.run.started")) + "\n", encoding="utf-8")
    rx = Receiver()
    result = sender(tmp_path, rx).run_once([src], dry_run=True)
    assert rx.calls == 0 and result.read == 2
    assert result.by_type == {"llm.request": 1, "agent.run.started": 1}
    assert result.actions_estimate == 1
    assert not (tmp_path / "q.jsonl").exists() and not (tmp_path / "state.json").exists()
    assert sender(tmp_path, rx).run_once([src]).sent == 2


def test_records_for_two_organizations_are_refused_before_anything_is_sent(tmp_path):
    src = tmp_path / "a.jsonl"
    write(src, [ev(1, tenant_id="t1"), ev(2, tenant_id="t2")])
    rx = Receiver()
    with pytest.raises(MixedTenantError):
        sender(tmp_path, rx).run_once([src])
    assert rx.calls == 0


def test_the_organization_is_remembered_across_runs(tmp_path):
    a = tmp_path / "a.jsonl"
    write(a, [ev(1, tenant_id="t1")])
    rx = Receiver()
    sender(tmp_path, rx).run_once([a])
    write(a, [ev(1, tenant_id="t1"), ev(2, tenant_id="t2")])
    with pytest.raises(MixedTenantError):
        sender(tmp_path, rx).run_once([a])


def test_a_replaced_smaller_file_is_read_again_from_the_start(tmp_path):
    src = tmp_path / "a.jsonl"
    write(src, [ev(i) for i in range(4)])
    rx = Receiver()
    sender(tmp_path, rx).run_once([src])
    write(src, [ev(10)])
    assert sender(tmp_path, rx).run_once([src]).sent == 1
    assert rx.ids()[-1] == "e10"


def test_events_older_than_300_seconds_are_counted_as_late(tmp_path):
    src = tmp_path / "a.jsonl"
    write(src, [ev(1, ts="2026-12-01T00:00:00+00:00"), ev(2, ts="2026-12-01T00:10:00+00:00")])
    now = 1796083200 + 600 + 60  # 2026-12-01T00:11:00Z
    rx = Receiver()
    result = JsonlSender(rx.send, rx.last_status, state_path=tmp_path / "s.json", quarantine_path=tmp_path / "q.jsonl", clock=lambda: now).run_once([src])
    assert result.late == 1


@pytest.mark.parametrize(
    "given,expected",
    [
        ("https://argus.example.com", "https://argus.example.com"),
        ("https://argus.example.com/", "https://argus.example.com"),
        ("https://argus.example.com/v1/agent-runs/ingest", "https://argus.example.com"),
        ("https://argus.example.com/v1/agent-runs/ingest/", "https://argus.example.com"),
        ("  https://argus.example.com/prefix/v1/agent-runs/ingest ", "https://argus.example.com/prefix"),
    ],
)
def test_the_endpoint_never_carries_the_ingest_path_twice(given, expected):
    assert normalize_endpoint(given) == expected


def test_a_start_after_the_round_cap_is_still_sent_before_the_calls(tmp_path, monkeypatch):
    from senda_argus_hooks.collectors import jsonl_sender

    monkeypatch.setattr(jsonl_sender, "MAX_EVENTS_PER_ROUND", 3)
    src = tmp_path / "a.jsonl"
    calls = [ev(i, "tool_call.requested") for i in range(1, 8)]
    write(src, [*calls, ev(99, "agent.run.started", ts="2026-12-01T00:00:50+00:00")])
    rx = Receiver()
    result = sender(tmp_path, rx, batch_size=2).run_once([src])
    assert rx.ids()[0] == "e99"
    assert sorted(rx.ids()) == sorted([*(f"e{i}" for i in range(1, 8)), "e99"])
    assert len(rx.ids()) == 8  # 開始の事象を二重に送らない
    assert result.sent == 8 and result.read == 8


def test_a_start_in_a_later_file_is_sent_before_the_calls_of_an_earlier_file(tmp_path, monkeypatch):
    from senda_argus_hooks.collectors import jsonl_sender

    monkeypatch.setattr(jsonl_sender, "MAX_EVENTS_PER_ROUND", 2)
    (tmp_path / "in").mkdir()
    write(tmp_path / "in" / "a.jsonl", [ev(i, "tool_call.requested") for i in range(1, 6)])
    write(tmp_path / "in" / "b.jsonl", [ev(50, "agent.run.started", ts="2026-12-01T00:00:59+00:00")])
    rx = Receiver()
    sender(tmp_path, rx).run_once([tmp_path / "in"])
    assert rx.ids()[0] == "e50"
    assert len(rx.ids()) == 6


def test_a_rejected_start_is_isolated_once_not_twice(tmp_path):
    src = tmp_path / "a.jsonl"
    write(src, [ev(1, "tool_call.requested"), ev(9, "agent.run.started")])
    rx = Receiver(reject_ids={"e9"})
    result = sender(tmp_path, rx).run_once([src])
    assert result.quarantined == 1
    assert len((tmp_path / "q.jsonl").read_text().splitlines()) == 1
    assert rx.ids() == ["e1"]


def test_a_start_that_was_already_sent_in_an_earlier_run_is_not_sent_again(tmp_path):
    src = tmp_path / "a.jsonl"
    write(src, [ev(9, "agent.run.started"), ev(1, "tool_call.requested")])
    rx = Receiver()
    sender(tmp_path, rx).run_once([src])
    with src.open("a", encoding="utf-8") as h:
        h.write(json.dumps(ev(2, "tool_call.requested")) + "\n")
    sender(tmp_path, rx).run_once([src])
    assert rx.ids().count("e9") == 1
    assert sorted(rx.ids()) == ["e1", "e2", "e9"]


def test_a_replaced_file_of_the_same_size_is_read_from_the_start(tmp_path):
    src = tmp_path / "a.jsonl"
    write(src, [ev(i) for i in range(1, 6)])
    rx = Receiver()
    sender(tmp_path, rx).run_once([src])
    size = src.stat().st_size
    write(src, [ev(i, event_type="llm.request", run="run_b").copy() | {"event_id": f"f{i}"} for i in range(1, 6)])
    assert src.stat().st_size == size
    result = sender(tmp_path, rx).run_once([src])
    assert result.sent == 5 and result.quarantined == 0
    assert rx.ids()[-5:] == [f"f{i}" for i in range(1, 6)]


def test_a_replaced_file_that_grew_past_the_saved_position_is_read_from_the_start(tmp_path):
    src = tmp_path / "a.jsonl"
    write(src, [ev(i) for i in range(1, 4)])
    rx = Receiver()
    sender(tmp_path, rx).run_once([src])
    write(src, [ev(i) | {"event_id": f"g{i}"} for i in range(1, 12)])
    result = sender(tmp_path, rx).run_once([src])
    assert result.sent == 11 and result.quarantined == 0


def test_an_appended_file_keeps_its_position(tmp_path):
    src = tmp_path / "a.jsonl"
    write(src, [ev(i) for i in range(1, 4)])
    rx = Receiver()
    sender(tmp_path, rx).run_once([src])
    with src.open("a", encoding="utf-8") as h:
        h.write(json.dumps(ev(4)) + "\n")
    assert sender(tmp_path, rx).run_once([src]).sent == 1


def test_a_state_file_from_the_older_format_is_still_read(tmp_path):
    src = tmp_path / "a.jsonl"
    write(src, [ev(i) for i in range(1, 4)])
    (tmp_path / "state.json").write_text(json.dumps({"offsets": {str(src.resolve()): src.stat().st_size}}), encoding="utf-8")
    rx = Receiver()
    assert sender(tmp_path, rx).run_once([src]).sent == 0


def test_the_send_timeout_is_sixty_seconds_when_the_variable_is_unset_or_blank():
    assert SEND_TIMEOUT_SECONDS == 60
    assert send_timeout_seconds(None) == 60
    assert send_timeout_seconds("") == 60
    assert send_timeout_seconds("   ") == 60


def test_the_send_timeout_follows_the_variable_and_never_goes_below_one_second():
    assert send_timeout_seconds("15") == 15
    assert send_timeout_seconds(" 120 ") == 120
    assert send_timeout_seconds("0") == 1
    assert send_timeout_seconds("-5") == 1


def test_a_send_timeout_that_is_not_a_number_is_an_error():
    with pytest.raises(ValueError):
        send_timeout_seconds("soon")


def test_the_send_command_uses_the_default_batch_size_and_accepts_another():
    from senda_argus_hooks.cli.main import build_parser

    assert BATCH_SIZE == 50
    assert build_parser().parse_args(["send-jsonl", "a.jsonl"]).batch_size == 50
    assert build_parser().parse_args(["send-jsonl", "--batch-size", "10", "a.jsonl"]).batch_size == 10


class _Exporter:
    """送信の部品の模擬。受け取った設定と、1 回の送信に入った件数を残す。"""

    configs: list[dict] = []
    groups: list[int] = []

    def __init__(self, config):
        type(self).configs.append(dict(config))
        self.last_status = 200

    def send_sync(self, events):
        type(self).groups.append(len(events))
        return True


@pytest.fixture()
def exporter(monkeypatch):
    from senda_argus_hooks.exporters import argus

    _Exporter.configs = []
    _Exporter.groups = []
    monkeypatch.setattr(argus, "ArgusExporter", _Exporter)
    monkeypatch.setenv("SENDA_ARGUS_ENDPOINT", "http://receiver.invalid")
    monkeypatch.delenv("SENDA_ARGUS_TIMEOUT", raising=False)
    return _Exporter


def _run_send(tmp_path, *extra):
    from senda_argus_hooks.cli.main import main

    src = tmp_path / "a.jsonl"
    write(src, [ev(i) for i in range(120)])
    return main(["send-jsonl", "--state", str(tmp_path / "s.json"), *extra, str(src)])


def test_the_send_command_waits_sixty_seconds_and_sends_fifty_events_per_request(tmp_path, exporter):
    assert _run_send(tmp_path) == 0
    assert exporter.configs[0]["timeout"] == 60
    assert exporter.groups == [50, 50, 20]


def test_the_send_command_takes_the_timeout_from_the_variable(tmp_path, exporter, monkeypatch):
    monkeypatch.setenv("SENDA_ARGUS_TIMEOUT", "25")
    assert _run_send(tmp_path, "--batch-size", "100") == 0
    assert exporter.configs[0]["timeout"] == 25
    assert exporter.groups == [100, 20]
