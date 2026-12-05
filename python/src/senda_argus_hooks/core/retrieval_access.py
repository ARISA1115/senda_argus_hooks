"""検索結果の文書ごとの識別子と内容のハッシュ、アクセス区分、要求した利用者の集団を作る。

検知側は、文書ごとの変化と、権限の外の文書が返った食い違いをハッシュだけで判定する。
本文とメタデータの原文は送らない。区分の意味は Argus が決めず、顧客が指定した鍵の値の一致だけを見る。

要求した利用者の集団は、アプリが名乗る値である。送り手が決めるため、権限の判断には使われない。
Argus は、申告された集団と文書の区分の食い違いを記録として示すだけである。
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator, Mapping
from contextvars import ContextVar
from typing import Any

from senda_argus_hooks.core.hashing import sha256_value
from senda_argus_hooks.core.runtime import get_config

# 1 回の記録へ載せる文書の数と、1 つの文書または 1 回の記録へ載せる区分の数の上限。
MAX_DOCUMENTS = 64
MAX_LABELS_PER_DOCUMENT = 16
MAX_REQUESTER_GROUPS = 32

_requester: ContextVar[tuple[str, ...]] = ContextVar(
    "senda_requester_groups", default=()
)


def access_label(key: str, value: Any) -> str:
    """区分の鍵と値の対のハッシュ。文書の区分と利用者の集団は、同じ関数で作るため一致を比べられる。"""
    return sha256_value({"key": key, "value": str(value)})


def _label_values(raw: Any) -> list[str]:
    if raw is None or isinstance(raw, (bytes, dict)):
        return []
    if isinstance(raw, (list, tuple, set, frozenset)):
        return [
            str(v)
            for v in raw
            if v is not None and not isinstance(v, (dict, list, tuple, set))
        ]
    return [str(raw)]


def requester_labels(scope: Mapping[str, Any] | None) -> tuple[str, ...]:
    """利用者の所属を {区分の鍵: 値または値の一覧} で受け取り、区分のハッシュの並びにする。"""
    if not isinstance(scope, Mapping):
        return ()
    out: list[str] = []
    for key, raw in scope.items():
        for value in _label_values(raw):
            label = access_label(str(key), value)
            if label not in out:
                out.append(label)
            if len(out) >= MAX_REQUESTER_GROUPS:
                return tuple(out)
    return tuple(out)


@contextlib.contextmanager
def requester_scope(scope: Mapping[str, Any] | None) -> Iterator[None]:
    """この中の検索を、scope に属する利用者の依頼として記録する。

    scope は文書の区分の鍵と同じ名前で書く (例: {"department": "sales"})。非同期の処理にも引き継がれる。
    """
    token = _requester.set(requester_labels(scope))
    try:
        yield
    finally:
        _requester.reset(token)


def requester_groups(extra: Mapping[str, Any] | None = None) -> list[str]:
    """検索 1 回の依頼元の集団のハッシュ。個別に渡された値を先に、文脈の値を次に使う。"""
    explicit = requester_labels(extra)
    return list(explicit or _requester.get())


def _metadata_of(node: Any) -> Mapping[str, Any]:
    if isinstance(node, Mapping):
        meta = node.get("metadata")
    else:
        meta = getattr(node, "metadata", None)
    return meta if isinstance(meta, Mapping) else {}


def _document_labels(node: Any, keys: tuple[str, ...]) -> list[str]:
    meta = _metadata_of(node)
    labels: list[str] = []
    for key in keys:
        for value in _label_values(meta.get(key)):
            label = access_label(key, value)
            if label not in labels:
                labels.append(label)
            if len(labels) >= MAX_LABELS_PER_DOCUMENT:
                return labels
    return labels


def document_entries(
    items: list[Any],
    *,
    document_id: Any,
    text_of: Any,
    node_of: Any,
) -> list[dict[str, Any]]:
    """検索結果の文書ごとに {id, hash, labels} を作る。識別子の無い文書は載せない。

    id は文書の識別子のハッシュ、hash は本文のハッシュ。本文を持たない文書は hash を載せない。
    labels は、設定の鍵 (access_label_keys) の値を鍵と値の対のハッシュにしたもので、鍵が無ければ載せない。
    """
    keys = tuple(get_config().access_label_keys or ())
    entries: list[dict[str, Any]] = []
    for item in items[:MAX_DOCUMENTS]:
        raw_id = document_id(item)
        if not raw_id:
            continue
        entry: dict[str, Any] = {"id": sha256_value(raw_id)}
        text = text_of(item)
        if text is not None:
            entry["hash"] = sha256_value(text)
        if keys:
            labels = _document_labels(node_of(item), keys)
            if labels:
                entry["labels"] = labels
        entries.append(entry)
    return entries


def retriever_permission_filter(retriever: Any) -> bool | None:
    """retriever が権限の絞り込みを持つか。読める retriever だけ答え、読めなければ None を返す。

    LlamaIndex の retriever は絞り込みを _filters (MetadataFilters) に持つ。None を返すと、検知側は
    絞り込みの有無を判定に使わない。未確認を「絞り込み無し」と書くと、絞り込みの脱落の誤検知になる。
    """
    for attr in ("_filters", "filters"):
        if hasattr(retriever, attr):
            value = getattr(retriever, attr, None)
            if value is None:
                return False
            inner = getattr(value, "filters", value)
            try:
                return bool(inner)
            except Exception:  # noqa: BLE001 - 観測の失敗で計装対象の呼び出しを止めない
                return None
    return None
