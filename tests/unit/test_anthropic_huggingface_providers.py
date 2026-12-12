import httpx
import numpy as np
import pytest

from api.config import Settings
from api.models import ModelHub
from api.settings_store import SettingsError, answer_model_for, validate
from core.providers.anthropic import AnthropicProvider
from core.providers.huggingface import HuggingFaceProvider


def sse(*events: str) -> bytes:
    return "".join(f"event: x\ndata: {e}\n\n" for e in events).encode()


def claude(handler):
    return AnthropicProvider("test-key", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_claude_streams_only_the_text_pieces() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["headers"], seen["body"] = request.headers, request.read()
        return httpx.Response(
            200,
            content=sse(
                '{"type":"message_start"}',
                '{"type":"content_block_delta","delta":{"type":"text_delta","text":"Hello "}}',
                '{"type":"content_block_delta","delta":{"type":"text_delta","text":"world [1]"}}',
                '{"type":"message_stop"}',
            ),
        )

    out = list(claude(handler).stream_chat(system="s", prompt="p", model="claude-haiku-4-5-20251001", max_tokens=50))
    assert out == ["Hello ", "world [1]"]
    assert seen["headers"]["x-api-key"] == "test-key" and b'"stream":true' in seen["body"].replace(b" ", b"")


def test_claude_rejected_key_gives_a_plain_message_without_the_key() -> None:
    provider = claude(lambda r: httpx.Response(401, content=b"{}"))
    with pytest.raises(RuntimeError, match="rejected the API key") as e:
        list(provider.stream_chat(system="s", prompt="p", model="m", max_tokens=5))
    assert "test-key" not in str(e.value)


def test_claude_stream_error_event_is_raised() -> None:
    provider = claude(
        lambda r: httpx.Response(200, content=sse('{"type":"error","error":{"type":"overloaded_error"}}'))
    )
    with pytest.raises(RuntimeError, match="overloaded_error"):
        list(provider.stream_chat(system="s", prompt="p", model="m", max_tokens=5))


def test_claude_cannot_embed_and_says_what_to_do() -> None:
    with pytest.raises(RuntimeError, match="EMBEDDING_PROVIDER"):
        claude(lambda r: httpx.Response(200)).embed(["x"], model="m", dim=4)


def test_claude_needs_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        AnthropicProvider("")


class FakeFastEmbed:
    def embed(self, texts):
        return (np.full(384, i + 1, dtype=np.float32) for i, _ in enumerate(texts))


def test_local_embeddings_are_unit_length_and_the_model_loads_once() -> None:
    loads = []
    provider = HuggingFaceProvider(loader=lambda name: loads.append(name) or FakeFastEmbed())
    vectors = provider.embed(["a", "b"], model="BAAI/bge-small-en-v1.5", dim=384)
    provider.embed(["c"], model="BAAI/bge-small-en-v1.5", dim=384)
    assert vectors.shape == (2, 384) and np.allclose(np.linalg.norm(vectors, axis=1), 1)
    assert loads == ["BAAI/bge-small-en-v1.5"]


def test_local_embeddings_reject_wrong_size_and_unknown_models() -> None:
    provider = HuggingFaceProvider(loader=lambda name: FakeFastEmbed())
    with pytest.raises(ValueError, match="size 384"):
        provider.embed(["a"], model="BAAI/bge-small-en-v1.5", dim=1536)
    with pytest.raises(ValueError, match="supported local model"):
        provider.embed(["a"], model="gemini-embedding-001", dim=384)
    assert provider.embed([], model="BAAI/bge-small-en-v1.5", dim=384).shape == (0, 384)


def test_local_provider_cannot_answer() -> None:
    with pytest.raises(RuntimeError, match="ANSWER_PROVIDER"):
        list(HuggingFaceProvider().stream_chat(system="s", prompt="p", model="m", max_tokens=5))


def settings(**kw) -> Settings:
    return Settings(app_env="test", **kw)


def test_providers_default_to_model_provider_and_can_differ() -> None:
    both = settings(model_provider="fake")
    assert (both.embedder_name, both.answerer_name) == ("fake", "fake")
    split = settings(model_provider="fake", embedding_provider="huggingface", answer_provider="anthropic")
    assert (split.embedder_name, split.answerer_name) == ("huggingface", "anthropic")


def test_the_hub_builds_each_job_from_its_own_provider() -> None:
    hub = ModelHub(settings(embedding_provider="huggingface", answer_provider="anthropic", anthropic_api_key="k"))
    assert hub.embedder().name == "huggingface" and hub.answerer().name == "anthropic"


def test_validation_checks_each_model_against_its_own_provider() -> None:
    good = {"embedding_model": "BAAI/bge-small-en-v1.5", "embedding_dim": 384, "answer_model": "claude-sonnet-5-5"}
    validate(good, "huggingface", "anthropic")
    with pytest.raises(SettingsError, match="answer model"):
        validate({**good, "answer_model": "gemini-3.8-flash"}, "huggingface", "anthropic")
    with pytest.raises(SettingsError, match="embedding model"):
        validate({**good, "embedding_model": "gemini-embedding-001"}, "huggingface", "anthropic")
    with pytest.raises(SettingsError, match="set the embedding size to 384"):
        validate({**good, "embedding_dim": 1536}, "huggingface", "anthropic")


def test_an_answer_model_from_another_vendor_is_replaced_by_this_vendors_default() -> None:
    assert answer_model_for("anthropic", "gemini-3.5-flash-lite") == "claude-haiku-4-5-20251001"
    assert answer_model_for("anthropic", "claude-opus-5-5") == "claude-opus-5-5"
    assert answer_model_for("fake", "anything") == "anything"


def test_building_the_answerer_first_does_not_make_it_the_embedder() -> None:
    hub = ModelHub(settings(embedding_provider="huggingface", answer_provider="anthropic", anthropic_api_key="k"))
    assert hub.answerer().name == "anthropic"
    assert hub.embedder().name == "huggingface"


def test_a_fresh_install_defaults_follow_the_chosen_providers() -> None:
    from api.settings_store import default_retrieval

    local = default_retrieval("huggingface", "anthropic")
    assert (local.embedding_model, local.embedding_dim, local.answer_model, local.relevance_threshold) == (
        "BAAI/bge-small-en-v1.5",
        384,
        "claude-haiku-4-5-20251001",
        0.64,
    )
    assert default_retrieval("gemini", "gemini").embedding_model == "gemini-embedding-001"
