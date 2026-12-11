import json
from pathlib import Path

import httpx
import pytest

from core.files import FileNotInStore, LocalFileStore
from core.parsing.ocr import DocumentIntelligenceOcr, OcrError


def test_files_round_trip_and_delete(tmp_path: Path) -> None:
    store = LocalFileStore(tmp_path)
    store.put("documents/abc/def", b"hello")
    assert store.exists("documents/abc/def") and store.get("documents/abc/def") == b"hello"
    store.put("documents/abc/def", b"changed")
    assert store.get("documents/abc/def") == b"changed"
    store.delete("documents/abc/def")
    store.delete("documents/abc/def")  # removing twice is fine
    assert not store.exists("documents/abc/def")
    with pytest.raises(FileNotInStore):
        store.get("documents/abc/def")
    assert [p.name for p in (tmp_path / "documents/abc").iterdir()] == []  # no half-written leftovers


@pytest.mark.parametrize(
    "key",
    [
        "../outside",
        "documents/../../outside",
        "/etc/passwd",
        "a//b",
        "a/./b",
        "..",
        "",
        "a\\b",
        "documents/..",
        ".hidden",
    ],
)
def test_keys_that_could_escape_the_folder_are_refused(tmp_path: Path, key: str) -> None:
    store = LocalFileStore(tmp_path / "root")
    for call in (
        lambda: store.put(key, b"x"),
        lambda: store.get(key),
        lambda: store.delete(key),
        lambda: store.exists(key),
    ):
        with pytest.raises(ValueError):
            call()
    assert not (tmp_path / "outside").exists()


def _service(polls_before_done: int = 1, fail: bool = False) -> tuple[httpx.Client, list[httpx.Request]]:
    seen: list[httpx.Request] = []
    state = {"polls": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(202, headers={"operation-location": "https://di.example/operations/1"})
        state["polls"] += 1
        if fail:
            return httpx.Response(200, json={"status": "failed"})
        if state["polls"] <= polls_before_done:
            return httpx.Response(200, json={"status": "running"})
        pages = [{"pageNumber": 2, "lines": [{"content": "Scanned line one"}, {"content": "line two"}]}]
        return httpx.Response(200, json={"status": "succeeded", "analyzeResult": {"pages": pages}})

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_ocr_sends_the_pdf_and_page_numbers_and_returns_text() -> None:
    client, seen = _service()
    ocr = DocumentIntelligenceOcr("https://di.example/", "the-key", client=client, sleep=lambda _: None)
    assert ocr.read_pages(b"%PDF-bytes", [2, 5]) == {2: "Scanned line one\nline two"}
    start = seen[0]
    assert start.url.path == "/documentintelligence/documentModels/prebuilt-read:analyze"
    assert start.url.params["pages"] == "2,5" and start.content == b"%PDF-bytes"
    assert start.headers["ocp-apim-subscription-key"] == "the-key"


def test_ocr_failure_is_reported_as_a_service_problem() -> None:
    client, _ = _service(fail=True)
    with pytest.raises(OcrError):
        DocumentIntelligenceOcr("https://di.example", "k", client=client, sleep=lambda _: None).read_pages(b"x", [1])


def test_ocr_gives_up_when_the_service_never_finishes() -> None:
    client, _ = _service(polls_before_done=10**6)
    ocr = DocumentIntelligenceOcr("https://di.example", "k", client=client, sleep=lambda _: None, max_polls=3)
    with pytest.raises(OcrError, match="in time"):
        ocr.read_pages(b"x", [1])


def test_ocr_error_messages_never_include_the_key_or_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=json.dumps({"error": "bad key the-key"}))

    ocr = DocumentIntelligenceOcr(
        "https://di.example", "the-key", client=httpx.Client(transport=httpx.MockTransport(handler))
    )
    with pytest.raises(OcrError) as e:
        ocr.read_pages(b"x", [1])
    assert "the-key" not in str(e.value)
