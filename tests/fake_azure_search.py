"""An in-memory stand-in for the Azure AI Search REST API, just enough for AzureSearchBackend.

It copies the behaviours that matter for permissions: a vector query's own `filter` REPLACES the request-level
filter (as in the real service), and filters are evaluated before ranking. It is not Azure: real scoring,
analyzers and indexing delay are not modelled.
"""

import json
import re
from typing import Any

import httpx
import numpy as np
from rank_bm25 import BM25Okapi

from core.search.local import tokenize

_IN = re.compile(r"^search\.in\((\w+), '(.*)', ','\)$")
_EQ = re.compile(r"^(\w+) eq '(.*)'$")


def _matches(flt: str | None, doc: dict[str, Any]) -> bool:
    if not flt:
        return True
    if m := _IN.match(flt):
        return str(doc.get(m.group(1))) in m.group(2).split(",")
    if m := _EQ.match(flt):
        return str(doc.get(m.group(1))) == m.group(2).replace("''", "'")
    raise AssertionError(f"the fake does not understand the filter {flt!r}")


class FakeAzureSearch:
    def __init__(self) -> None:
        self.indexes: dict[str, dict[str, Any]] = {}
        self.docs: dict[str, dict[str, dict[str, Any]]] = {}
        self.requests: list[tuple[str, str, dict[str, Any] | None]] = []

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert request.headers.get("api-key") == "test-key", "every call must carry the key"
        body = json.loads(request.content) if request.content else None
        self.requests.append((request.method, request.url.path, body))
        parts = request.url.path.strip("/").split("/")
        if request.method == "PUT" and parts[0] == "indexes":
            self.indexes[parts[1]] = body or {}
            self.docs.setdefault(parts[1], {})
            return httpx.Response(201, json=body)
        index, action = parts[1], parts[-1]
        store = self.docs[index]
        assert body is not None
        if action == "index":
            for item in body["value"]:
                kind = item["@search.action"]
                if kind == "delete":
                    store.pop(item["id"], None)
                else:
                    store[item["id"]] = {k: v for k, v in item.items() if k != "@search.action"}
            return httpx.Response(200, json={"value": [{"key": i["id"], "status": True} for i in body["value"]]})
        return httpx.Response(200, json=self._search(store, body))

    def _search(self, store: dict[str, dict[str, Any]], body: dict[str, Any]) -> dict[str, Any]:
        top = body.get("top", 50)
        select = body["select"].split(",") if body.get("select") else None
        glob = body.get("filter")
        if body.get("vectorQueries"):
            vq = body["vectorQueries"][0]
            flt = vq.get("filter")  # a vector query's filter replaces the global one, as in Azure
            rows = [d for d in store.values() if _matches(flt, d)]
            q = np.asarray(vq["vector"], dtype=np.float32)
            scored = sorted(((float(np.dot(np.asarray(d["vector"]), q)), d) for d in rows), key=lambda x: -x[0])
            scored = [((1 + c) / 2, d) for c, d in scored[: vq["k"]]]
        else:
            rows = [d for d in store.values() if _matches(glob, d)]
            words = body.get("search", "*")
            if words == "*":
                scored = [(1.0, d) for d in rows]
            elif rows:
                bm = BM25Okapi([tokenize(d["text"]) for d in rows])
                scores = bm.get_scores(tokenize(words))
                scored = sorted(
                    ((float(s), d) for s, d in zip(scores, rows, strict=True) if s > 0), key=lambda x: -x[0]
                )
            else:
                scored = []
        out: dict[str, Any] = {}
        if body.get("count"):
            out["@odata.count"] = len(scored)
        out["value"] = [
            {**({k: v for k, v in d.items() if k in select} if select else d), "@search.score": s}
            for s, d in scored[:top]
        ]
        return out
