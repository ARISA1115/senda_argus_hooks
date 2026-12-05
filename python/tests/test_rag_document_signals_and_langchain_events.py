"""文書ごとの項目、権限の絞り込み、LangChain の rag.query と embedding の送出を固定する。"""

import asyncio
import contextlib
import json
from pathlib import Path

from senda_argus_hooks import register, shutdown
from senda_argus_hooks.core.hashing import sha256_value
from senda_argus_hooks.core.retrieval_access import access_label, requester_scope
from senda_argus_hooks.integrations import instrument_embeddings
from senda_argus_hooks.integrations.langchain import SendaArgusCallbackHandler
from senda_argus_hooks.integrations.llamaindex import retrieve_with_argus


def _events(path: Path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _first(events, event_type):
    return next(e for e in events if e["event_type"] == event_type)


class Doc:
    """LangChain の Document と同じ形。id と metadata と page_content を持ち、スコアは持たない。"""

    def __init__(self, doc_id, text, **metadata):
        self.id = doc_id
        self.page_content = text
        self.metadata = metadata


class Filters:
    def __init__(self, filters):
        self.filters = filters


class FilteredRetriever:
    name = "kb"

    def __init__(self, filters):
        self._filters = filters

    def retrieve(self, query):
        return [Doc("d1", "alpha", department="finance")]


class PlainRetriever:
    name = "plain"

    def retrieve(self, query):
        return [Doc("d1", "alpha")]


@contextlib.contextmanager
def _session(tmp_path, **kwargs):
    out = tmp_path / "events.jsonl"
    register(
        exporters=[{"type": "jsonl", "path": str(out)}], auto_instrument=False, **kwargs
    )
    try:
        yield out
    finally:
        shutdown()


def test_completed_carries_one_entry_per_document(tmp_path):
    with _session(tmp_path, access_label_keys=["department"]) as out:
        retrieve_with_argus(PlainRetriever(), "q", framework="langchain")
    done = _first(_events(out), "retrieval.completed")
    docs = done["data"]["retrieval"]["documents"]
    assert docs == [{"id": sha256_value("d1"), "hash": sha256_value("alpha")}]


def test_labels_are_hashed_pairs_of_the_configured_keys_only(tmp_path):
    with _session(tmp_path, access_label_keys=["department"]) as out:
        retrieve_with_argus(FilteredRetriever(Filters([1])), "q", framework="langchain")
    done = _first(_events(out), "retrieval.completed")
    doc = done["data"]["retrieval"]["documents"][0]
    assert doc["labels"] == [access_label("department", "finance")]
    assert "finance" not in json.dumps(done)


def test_no_labels_when_no_key_is_configured(tmp_path):
    with _session(tmp_path) as out:
        retrieve_with_argus(FilteredRetriever(Filters([1])), "q", framework="langchain")
    done = _first(_events(out), "retrieval.completed")
    assert "labels" not in done["data"]["retrieval"]["documents"][0]


def test_requester_groups_come_from_the_scope_and_match_label_hashes(tmp_path):
    with (
        _session(tmp_path, access_label_keys=["department"]) as out,
        requester_scope({"department": "sales"}),
    ):
        retrieve_with_argus(FilteredRetriever(Filters([1])), "q", framework="langchain")
    done = _first(_events(out), "retrieval.completed")
    assert done["data"]["retrieval"]["requester_groups"] == [
        access_label("department", "sales")
    ]


def test_no_requester_groups_without_a_scope(tmp_path):
    with _session(tmp_path) as out:
        retrieve_with_argus(PlainRetriever(), "q", framework="langchain")
    done = _first(_events(out), "retrieval.completed")
    assert "requester_groups" not in done["data"]["retrieval"]


def test_permission_filter_is_true_false_or_absent(tmp_path):
    with _session(tmp_path) as out:
        retrieve_with_argus(
            FilteredRetriever(Filters([1])), "q", framework="llamaindex"
        )
        retrieve_with_argus(FilteredRetriever(None), "q", framework="llamaindex")
        retrieve_with_argus(PlainRetriever(), "q", framework="llamaindex")
    requested = [
        e["data"]["retrieval"]
        for e in _events(out)
        if e["event_type"] == "retrieval.requested"
    ]
    assert [r.get("permission_filter", "absent") for r in requested] == [
        True,
        False,
        "absent",
    ]


def test_langchain_handler_names_the_retriever_when_serialized_is_none(tmp_path):
    handler = SendaArgusCallbackHandler()
    with _session(tmp_path) as out:
        handler.on_retriever_start(
            None,
            "q",
            run_id="r1",
            name="VectorStoreRetriever",
            metadata={
                "ls_retriever_name": "chroma",
                "ls_vector_store_provider": "Chroma",
            },
        )
        handler.on_retriever_end([Doc("d1", "alpha", source="kb.md")], run_id="r1")
    events = _events(out)
    types = [e["event_type"] for e in events]
    assert types == [
        "rag.query.started",
        "retrieval.requested",
        "retrieval.completed",
        "rag.query.completed",
    ]
    requested = events[1]["data"]["retrieval"]
    assert requested["retriever_name"] == "chroma"
    assert requested["vector_store"] == "Chroma"


def test_langchain_rag_query_events_match_the_llamaindex_shape(tmp_path):
    handler = SendaArgusCallbackHandler()
    with _session(tmp_path) as out:
        handler.on_retriever_start({"name": "kb"}, "q", run_id="r1")
        handler.on_retriever_end([Doc("d1", "alpha"), Doc("d2", "beta")], run_id="r1")
    events = {e["event_type"]: e for e in _events(out)}
    started = events["rag.query.started"]["data"]["rag"]
    completed = events["rag.query.completed"]["data"]["rag"]
    assert started["query_hash"] == sha256_value("q") == completed["query_hash"]
    assert completed["context_count"] == 2
    assert completed["context_hash"] == sha256_value(["alpha", "beta"])
    assert events["retrieval.completed"]["data"]["retrieval"]["result_count"] == 2


def test_langchain_retriever_error_ends_the_rag_query(tmp_path):
    handler = SendaArgusCallbackHandler()
    with _session(tmp_path) as out:
        handler.on_retriever_start({"name": "kb"}, "q", run_id="r1")
        handler.on_retriever_error(RuntimeError("boom"), run_id="r1")
    types = [e["event_type"] for e in _events(out)]
    assert types == [
        "rag.query.started",
        "retrieval.requested",
        "retrieval.failed",
        "rag.query.failed",
    ]


def test_langchain_requester_from_runnable_config_metadata(tmp_path):
    handler = SendaArgusCallbackHandler()
    with _session(tmp_path, access_label_keys=["department"]) as out:
        handler.on_retriever_start(
            None,
            "q",
            run_id="r1",
            metadata={"argus_requester": {"department": "sales"}},
        )
        handler.on_retriever_end(
            [Doc("d1", "alpha", department="finance")], run_id="r1"
        )
    done = _first(_events(out), "retrieval.completed")[
        "data"
    ]["retrieval"]
    assert done["requester_groups"] == [access_label("department", "sales")]
    assert done["documents"][0]["labels"] == [access_label("department", "finance")]


class FakeEmbeddings:
    model = "fake-embed"

    def embed_query(self, text):
        return [0.1, 0.2, 0.3]

    def embed_documents(self, texts):
        return [[0.1, 0.2, 0.3] for _ in texts]

    async def aembed_query(self, text):
        return [0.1, 0.2, 0.3]


def test_wrapped_embeddings_send_embedding_events_and_keep_behavior(tmp_path):
    wrapped = instrument_embeddings(FakeEmbeddings())
    with _session(tmp_path) as out:
        assert wrapped.embed_query("q") == [0.1, 0.2, 0.3]
        assert len(wrapped.embed_documents(["a", "b"])) == 2
        assert asyncio.run(wrapped.aembed_query("q")) == [0.1, 0.2, 0.3]
        assert wrapped.model == "fake-embed"
    events = _events(out)
    requested = [e for e in events if e["event_type"] == "embedding.requested"]
    assert len(requested) == 3
    assert requested[0]["data"]["embedding"]["input_hash"] == sha256_value("q")
    assert requested[0]["data"]["embedding"]["model"] == "fake-embed"
    assert len([e for e in events if e["event_type"] == "embedding.completed"]) == 3


class ChunkNode:
    """LlamaIndex のノードと同じ形。1 つの文書が複数のノードに分かれ、ref_doc_id は共通になる。"""

    def __init__(self, node_id, ref_doc_id, text):
        self.node_id = node_id
        self.ref_doc_id = ref_doc_id
        self.text = text
        self.metadata = {}


class ChunkRetriever:
    name = "chunks"

    def __init__(self, nodes):
        self._nodes = nodes

    def retrieve(self, query):
        return list(self._nodes)


def test_chunks_of_one_document_get_distinct_ids_that_match_their_hash(tmp_path):
    nodes = [ChunkNode("n1", "doc", "first part"), ChunkNode("n2", "doc", "second part")]
    with _session(tmp_path) as out:
        retrieve_with_argus(ChunkRetriever(nodes), "q", framework="llamaindex")
    done = _first(_events(out), "retrieval.completed")
    docs = done["data"]["retrieval"]["documents"]
    assert len({d["id"] for d in docs}) == 2
    assert docs[0]["id"] == sha256_value("doc#n1")
    assert docs[0]["hash"] == sha256_value("first part")


def test_the_same_chunk_keeps_its_id_when_another_chunk_is_retrieved(tmp_path):
    first = [ChunkNode("n1", "doc", "first part")]
    second = [ChunkNode("n2", "doc", "second part"), ChunkNode("n1", "doc", "first part")]
    with _session(tmp_path) as out:
        retrieve_with_argus(ChunkRetriever(first), "q1", framework="llamaindex")
        retrieve_with_argus(ChunkRetriever(second), "q2", framework="llamaindex")
    dones = [e for e in _events(out) if e["event_type"] == "retrieval.completed"]
    by_id = {}
    for event in dones:
        for d in event["data"]["retrieval"]["documents"]:
            by_id.setdefault(d["id"], set()).add(d["hash"])
    assert all(len(hashes) == 1 for hashes in by_id.values())


def test_wrapped_embeddings_pass_the_langchain_embeddings_isinstance_check():
    import pytest

    embeddings_module = pytest.importorskip("langchain_core.embeddings")
    wrapped = instrument_embeddings(FakeEmbeddings())
    assert isinstance(wrapped, embeddings_module.Embeddings)
