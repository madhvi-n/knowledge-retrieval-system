"""Azure AI Search as a SearchBackend, over its REST API.

Two filtered queries (one by meaning, one by keywords) are merged here with the same Reciprocal Rank Fusion
as the local backend, so every hit still knows its dense and sparse rank for the "why this passage" panel.

The collection filter is sent with BOTH queries, and the vector query repeats it in its own `filter`: a
vector-level filter replaces the global one, so leaving it out would search every collection.

Index names carry the vector size (`<name>-<dim>`): the size is fixed when an index is created, so changing
the embedding size starts a new empty index instead of failing. Azure makes new and removed passages
searchable a moment after the write (usually within a second or two), not at the instant of the call.
"""

import re
from collections.abc import Callable, Collection, Sequence
from typing import Any

import httpx
import numpy as np

from core import telemetry
from core.search.base import Chunk, SearchBackend, SearchHit, Vector
from core.search.fusion import reciprocal_rank_fusion

API_VERSION = "2024-07-01"
BATCH = 500
SEARCH_SCOPE = "https://search.azure.com/.default"
FIELDS = "id,collection_id,document_id,document_name,page,heading_path,ordinal,text,token_count,version_id,vector"
# Characters that change the meaning of a keyword query. A user's question must be treated as plain words.
_OPERATORS = re.compile(r'[+\-|"*()~\\/^{}\[\]:<>!?&=;,]')
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9._:-]+$")


def _quote(value: str) -> str:
    return value.replace("'", "''")


def in_filter(field: str, values: Collection[str]) -> str:
    """`search.in(field, 'a,b', ',')`. Values are ids and names the app generates; refuse anything that could
    end the list or the string early, rather than trying to escape it."""
    for v in values:
        if not _SAFE_VALUE.match(v):
            raise ValueError("unsafe value in a search filter")
    return f"search.in({field}, '{','.join(sorted(values))}', ',')"


def keywords(text: str) -> str:
    return " ".join(_OPERATORS.sub(" ", text).split())


class AzureSearchBackend(SearchBackend):
    def __init__(
        self,
        endpoint: str,
        index: str,
        dim: int,
        *,
        api_key: str = "",
        credential: Any = None,
        client: httpx.Client | None = None,
        version: Callable[[], int] | None = None,
    ):
        """`api_key` for development; otherwise a managed identity (`credential`, default DefaultAzureCredential).
        `version` supplies index_version when several processes share the index (see api/backends.py)."""
        self.dim = dim
        self._base = endpoint.rstrip("/")
        self._index = f"{index}-{dim}"
        self._key, self._credential = api_key, credential
        self._client = client or httpx.Client(timeout=httpx.Timeout(30, connect=10))
        self._counter = 0
        self._version = version

    # ------------------------------------------------------------------ plumbing

    def _headers(self) -> dict[str, str]:
        if self._key:
            return {"api-key": self._key}
        if self._credential is None:
            from azure.identity import DefaultAzureCredential

            self._credential = DefaultAzureCredential()
        return {"Authorization": f"Bearer {self._credential.get_token(SEARCH_SCOPE).token}"}

    def _call(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        r = self._client.request(
            method,
            f"{self._base}{path}",
            params={"api-version": API_VERSION},
            headers=self._headers(),
            json=body,
        )
        if r.status_code in (401, 403):
            raise RuntimeError("Azure AI Search refused the credentials. Check the search key or the role assignment.")
        r.raise_for_status()
        return r.json() if r.content else {}

    def _docs(self, body: dict[str, Any]) -> dict[str, Any]:
        return self._call("POST", f"/indexes/{self._index}/docs/search", body)

    @property
    def index_name(self) -> str:
        return self._index

    @property
    def index_version(self) -> int:
        return self._version() if self._version else self._counter

    def _changed(self) -> None:
        self._counter += 1

    def ensure_index(self) -> None:
        """Create the index when it is missing (idempotent)."""
        schema = {
            "name": self._index,
            "fields": [
                {"name": "id", "type": "Edm.String", "key": True, "filterable": True},
                {"name": "collection_id", "type": "Edm.String", "filterable": True},
                {"name": "document_id", "type": "Edm.String", "filterable": True},
                {"name": "version_id", "type": "Edm.String", "filterable": True},
                {"name": "document_name", "type": "Edm.String"},
                {"name": "page", "type": "Edm.Int32"},
                {"name": "heading_path", "type": "Edm.String"},
                {"name": "ordinal", "type": "Edm.Int32"},
                {"name": "token_count", "type": "Edm.Int32"},
                {"name": "text", "type": "Edm.String", "searchable": True, "analyzer": "standard.lucene"},
                {
                    "name": "vector",
                    "type": "Collection(Edm.Single)",
                    "searchable": True,
                    "retrievable": True,
                    "stored": True,
                    "dimensions": self.dim,
                    "vectorSearchProfile": "retriv-profile",
                },
            ],
            "vectorSearch": {
                "algorithms": [{"name": "retriv-hnsw", "kind": "hnsw", "hnswParameters": {"metric": "cosine"}}],
                "profiles": [{"name": "retriv-profile", "algorithm": "retriv-hnsw"}],
            },
        }
        self._call("PUT", f"/indexes/{self._index}", schema)

    # -------------------------------------------------------------------- writes

    def add(self, chunks: Sequence[Chunk], vectors: Vector) -> None:
        vectors = np.asarray(vectors, dtype=np.float32)
        if vectors.shape != (len(chunks), self.dim):
            raise ValueError(f"expected vectors of shape {(len(chunks), self.dim)}, got {vectors.shape}")
        for start in range(0, len(chunks), BATCH):
            batch = [
                {
                    "@search.action": "mergeOrUpload",
                    "id": c.id,
                    "collection_id": c.collection_id,
                    "document_id": c.document_id,
                    "version_id": c.version_id,
                    "document_name": c.document_name,
                    "page": c.page,
                    "heading_path": c.heading_path,
                    "ordinal": c.ordinal,
                    "token_count": c.token_count,
                    "text": c.text,
                    "vector": [float(x) for x in vectors[start + i]],
                }
                for i, c in enumerate(chunks[start : start + BATCH])
            ]
            self._call("POST", f"/indexes/{self._index}/docs/index", {"value": batch})
        if chunks:
            self._changed()

    def _delete_where(self, flt: str) -> int:
        removed = 0
        while True:
            found = self._docs({"search": "*", "filter": flt, "select": "id", "top": BATCH})["value"]
            if not found:
                break
            self._call(
                "POST",
                f"/indexes/{self._index}/docs/index",
                {"value": [{"@search.action": "delete", "id": d["id"]} for d in found]},
            )
            removed += len(found)
            if len(found) < BATCH:
                break
        if removed:
            self._changed()
        return removed

    def delete_document(self, document_id: str) -> int:
        return self._delete_where(f"document_id eq '{_quote(document_id)}'")

    def delete_version(self, version_id: str) -> int:
        return self._delete_where(f"version_id eq '{_quote(version_id)}'")

    # --------------------------------------------------------------------- reads

    @staticmethod
    def _chunk(doc: dict[str, Any]) -> Chunk:
        return Chunk(
            id=doc["id"],
            collection_id=doc["collection_id"],
            document_id=doc["document_id"],
            document_name=doc.get("document_name") or "",
            page=doc.get("page"),
            heading_path=doc.get("heading_path") or "",
            ordinal=doc.get("ordinal") or 0,
            text=doc.get("text") or "",
            token_count=doc.get("token_count") or 0,
            version_id=doc.get("version_id") or "",
        )

    def get_chunks(self, chunk_ids: Sequence[str]) -> dict[str, Chunk]:
        if not chunk_ids:
            return {}
        found = self._docs(
            {"search": "*", "filter": in_filter("id", set(chunk_ids)), "select": FIELDS, "top": len(chunk_ids)}
        )["value"]
        return {d["id"]: self._chunk(d) for d in found}

    def count(self, allowed_collection_ids: Collection[str]) -> int:
        if not allowed_collection_ids:
            return 0
        reply = self._docs(
            {"search": "*", "filter": in_filter("collection_id", allowed_collection_ids), "top": 0, "count": True}
        )
        return int(reply["@odata.count"])

    def hybrid(
        self,
        query_text: str,
        query_vector: Vector,
        allowed_collection_ids: Collection[str],
        k_dense: int,
        k_sparse: int,
        k_fused: int,
        rrf_k: int = 60,
    ) -> list[SearchHit]:
        if not allowed_collection_ids:
            return []
        flt = in_filter("collection_id", allowed_collection_ids)
        vector = [float(x) for x in np.asarray(query_vector, dtype=np.float32)]
        vector_query = {"kind": "vector", "vector": vector, "fields": "vector", "k": k_dense, "filter": flt}
        with telemetry.span("search.dense", backend="azure_search"):
            dense = self._docs(
                {
                    "vectorQueries": [vector_query],
                    "vectorFilterMode": "preFilter",
                    "filter": flt,
                    "select": FIELDS,
                    "top": k_dense,
                }
            )["value"]
        words = keywords(query_text)
        sparse: list[dict[str, Any]] = []
        if words:
            with telemetry.span("search.sparse", backend="azure_search"):
                sparse = self._docs(
                    {"search": words, "searchFields": "text", "filter": flt, "select": FIELDS, "top": k_sparse}
                )["value"]
        # With the cosine metric Azure reports (1 + cosine) / 2; convert back so scores match the local backend.
        dense_info = {d["id"]: (rank, 2 * float(d["@search.score"]) - 1, d) for rank, d in enumerate(dense, 1)}
        sparse_info = {d["id"]: (rank, float(d["@search.score"]), d) for rank, d in enumerate(sparse, 1)}
        with telemetry.span("search.fused"):
            fused = reciprocal_rank_fusion([d["id"] for d in dense], [d["id"] for d in sparse], k=rrf_k, top_n=k_fused)
        hits = []
        for fused_rank, (cid, rrf_score) in enumerate(fused, start=1):
            d, s = dense_info.get(cid), sparse_info.get(cid)
            doc = (d or s)[2]  # type: ignore[index]
            hits.append(
                SearchHit(
                    chunk=self._chunk(doc),
                    vector=np.asarray(doc["vector"], dtype=np.float32),
                    fused_rank=fused_rank,
                    rrf_score=rrf_score,
                    dense_rank=d[0] if d else None,
                    dense_score=d[1] if d else None,
                    sparse_rank=s[0] if s else None,
                    sparse_score=s[1] if s else None,
                )
            )
        return hits
