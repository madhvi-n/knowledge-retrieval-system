import httpx
import numpy as np
import pytest

from core.search.azure_search import AzureSearchBackend, in_filter, keywords
from tests.fake_azure_search import FakeAzureSearch
from tests.helpers import DIM, PROVIDER, embed, make_chunk


def backend(fake: FakeAzureSearch, **kw: object) -> AzureSearchBackend:
    b = AzureSearchBackend(
        "https://x.search.windows.net/", "chunks", DIM, api_key="test-key", client=fake.client(), **kw
    )  # type: ignore[arg-type]
    b.ensure_index()
    return b


def seeded(fake: FakeAzureSearch) -> AzureSearchBackend:
    b = backend(fake)
    cs = [
        make_chunk("a", "hr", "a.pdf", "annual leave policy"),
        make_chunk("b", "fin", "b.pdf", "annual budget review"),
    ]
    b.add(cs, PROVIDER.embed([c.text for c in cs], model="m", dim=DIM))
    return b


def test_the_index_name_carries_the_vector_size_and_the_schema_uses_cosine() -> None:
    fake = FakeAzureSearch()
    b = backend(fake)
    assert b.index_name == f"chunks-{DIM}"
    schema = fake.indexes[f"chunks-{DIM}"]
    vector = next(f for f in schema["fields"] if f["name"] == "vector")
    assert vector["dimensions"] == DIM and vector["retrievable"] is True
    assert schema["vectorSearch"]["algorithms"][0]["hnswParameters"]["metric"] == "cosine"
    assert next(f for f in schema["fields"] if f["name"] == "collection_id")["filterable"] is True


def test_every_query_carries_the_collection_filter_including_the_vector_subquery() -> None:
    fake = FakeAzureSearch()
    b = seeded(fake)
    fake.requests.clear()
    b.hybrid("annual leave", embed("annual leave"), {"hr"}, 5, 5, 5)
    searches = [body for _, path, body in fake.requests if path.endswith("/docs/search")]
    assert len(searches) == 2
    wanted = "search.in(collection_id, 'hr', ',')"
    for body in searches:
        assert body["filter"] == wanted
    vector_query = next(body for body in searches if "vectorQueries" in body)["vectorQueries"][0]
    assert vector_query["filter"] == wanted  # a vector-level filter replaces the global one, so it is repeated
    assert next(body for body in searches if "vectorQueries" in body)["vectorFilterMode"] == "preFilter"


def test_a_forgotten_vector_filter_would_leak_which_is_why_the_fake_models_it() -> None:
    fake = FakeAzureSearch()
    seeded(fake)
    store = fake.docs[f"chunks-{DIM}"]
    body = {
        "vectorQueries": [
            {"kind": "vector", "vector": [float(x) for x in embed("annual")], "fields": "vector", "k": 5}
        ],
        "filter": "search.in(collection_id, 'hr', ',')",
        "select": "id,collection_id",
    }
    leaked = fake._search(store, body)["value"]
    assert {d["collection_id"] for d in leaked} == {"hr", "fin"}


def test_nothing_is_searched_when_no_collection_is_allowed() -> None:
    fake = FakeAzureSearch()
    b = seeded(fake)
    fake.requests.clear()
    assert b.hybrid("annual", embed("annual"), set(), 5, 5, 5) == []
    assert b.count(set()) == 0
    assert fake.requests == []


def test_query_operators_in_a_question_are_plain_words() -> None:
    assert keywords('what is "the" policy? (ever) -not +this | that*') == "what is the policy ever not this that"
    assert keywords("a:b ~ c") == "a b c"
    assert keywords("?!") == ""


def test_a_question_made_only_of_operators_skips_the_keyword_query() -> None:
    fake = FakeAzureSearch()
    b = seeded(fake)
    fake.requests.clear()
    hits = b.hybrid("?!", embed("annual leave"), {"hr"}, 5, 5, 5)
    assert hits and all(h.sparse_rank is None for h in hits)
    assert sum("vectorQueries" not in (body or {}) for _, p, body in fake.requests if p.endswith("/search")) == 0


@pytest.mark.parametrize("bad", ["a','b", "a b", "a)", "", "x\\y", "a,b"])
def test_values_that_could_break_out_of_a_filter_are_refused(bad: str) -> None:
    with pytest.raises(ValueError, match="unsafe value"):
        in_filter("collection_id", {bad})


def test_ids_are_sorted_so_the_same_request_always_looks_the_same() -> None:
    assert in_filter("collection_id", {"b", "a", "c"}) == "search.in(collection_id, 'a,b,c', ',')"


def test_dense_scores_are_cosines_like_the_local_backend() -> None:
    fake = FakeAzureSearch()
    b = seeded(fake)
    hit = b.hybrid("annual leave policy", embed("annual leave policy"), {"hr"}, 5, 5, 5)[0]
    assert hit.dense_score == pytest.approx(1.0, abs=1e-4) and hit.chunk.id == "a"
    assert np.linalg.norm(hit.vector) == pytest.approx(1.0, abs=1e-4)


def test_the_vector_is_checked_before_anything_is_sent() -> None:
    fake = FakeAzureSearch()
    b = backend(fake)
    fake.requests.clear()
    with pytest.raises(ValueError):
        b.add([make_chunk("z", "hr", "z.pdf", "t")], np.zeros((1, DIM + 1), dtype=np.float32))
    assert fake.requests == []


def test_large_writes_are_sent_in_batches_and_deletes_page_through_results() -> None:
    fake = FakeAzureSearch()
    b = backend(fake)
    chunks = [make_chunk(f"c{i}", "hr", "big.pdf", f"word{i} text") for i in range(1203)]
    b.add(chunks, PROVIDER.embed([c.text for c in chunks], model="m", dim=DIM))
    writes = [body for _, p, body in fake.requests if p.endswith("/docs/index")]
    assert [len(w["value"]) for w in writes] == [500, 500, 203]
    assert b.count({"hr"}) == 1203
    assert b.delete_document("big.pdf") == 1203
    assert b.count({"hr"}) == 0


def test_the_index_version_can_come_from_outside_so_replicas_agree() -> None:
    fake = FakeAzureSearch()
    shared = {"v": 7}
    b = backend(fake, version=lambda: shared["v"])
    assert b.index_version == 7
    shared["v"] = 8
    assert b.index_version == 8
    own = seeded(FakeAzureSearch())
    before = own.index_version
    own.add([make_chunk("q", "hr", "q.pdf", "more")], PROVIDER.embed(["more"], model="m", dim=DIM))
    assert own.index_version > before


def test_refused_credentials_give_a_plain_message_that_does_not_echo_the_key() -> None:
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, json={"error": "nope"})))
    b = AzureSearchBackend("https://x.search.windows.net", "i", DIM, api_key="super-secret-key", client=client)
    with pytest.raises(RuntimeError, match="refused the credentials") as e:
        b.count({"hr"})
    assert "super-secret-key" not in str(e.value)


def test_a_managed_identity_token_is_used_when_there_is_no_key() -> None:
    seen: dict[str, str] = {}

    def handler(r: httpx.Request) -> httpx.Response:
        seen["auth"] = r.headers.get("authorization", "")
        return httpx.Response(200, json={"@odata.count": 3, "value": []})

    class Token:
        token = "aad-token"

    class Credential:
        def get_token(self, scope: str) -> Token:
            assert scope == "https://search.azure.com/.default"
            return Token()

    b = AzureSearchBackend(
        "https://x.search.windows.net",
        "i",
        DIM,
        credential=Credential(),
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    assert b.count({"hr"}) == 3 and seen["auth"] == "Bearer aad-token"
