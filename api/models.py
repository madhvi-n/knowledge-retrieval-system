"""The model providers the API uses. Built on first use, so the app starts without model keys.

Embedding and answering are separate jobs with separate providers (EMBEDDING_PROVIDER and
ANSWER_PROVIDER, each defaulting to MODEL_PROVIDER), because some vendors only do one of them.
"""

from api.config import Settings
from rag.providers import get_provider
from rag.providers.anthropic import AnthropicProvider
from rag.providers.azure_openai import AzureOpenAIProvider
from rag.providers.base import ModelProvider
from rag.providers.failover import FailoverProvider
from rag.providers.huggingface import HuggingFaceProvider


class ModelHub:
    def __init__(
        self,
        settings: Settings,
        primary: ModelProvider | None = None,
        secondary: ModelProvider | None = None,
        embedder: ModelProvider | None = None,
    ):
        """`primary` answers (and embeds too unless `embedder` is given). Tests pass them in."""
        self._settings, self._secondary = settings, secondary
        self._primary, self._embedder = primary, embedder
        self._shared = primary is not None and embedder is None  # tests: one injected provider does both jobs
        self._built: dict[str, ModelProvider] = {}

    def _build(self, name: str) -> ModelProvider:
        if name not in self._built:
            s = self._settings
            if name == "azure_openai":
                self._built[name] = AzureOpenAIProvider(
                    s.azure_openai_endpoint, s.azure_openai_key, reasoning_effort=s.azure_openai_reasoning_effort
                )
            elif name == "anthropic":
                self._built[name] = AnthropicProvider(s.anthropic_api_key)
            elif name == "huggingface":
                self._built[name] = HuggingFaceProvider(s.embedding_cache_dir)
            else:
                self._built[name] = get_provider(name)
        return self._built[name]

    def embedder(self) -> ModelProvider:
        """Embeds questions. Always the provider that built the index."""
        if self._embedder is not None:
            return self._embedder
        if self._shared:
            return self._primary  # type: ignore[return-value]
        self._embedder = self._build(self._settings.embedder_name)
        return self._embedder

    def primary_answerer(self) -> ModelProvider:
        if self._primary is None:
            self._primary = self._build(self._settings.answerer_name)
        return self._primary

    def answerer(self) -> ModelProvider:
        """A provider for one answer: the answer provider, with the secondary behind it when one is configured."""
        primary = self.primary_answerer()
        if self._secondary is None and self._settings.fallback_provider:
            self._secondary = self._build(self._settings.fallback_provider)
        if self._secondary is None:
            return primary
        return FailoverProvider(
            primary,
            self._secondary,
            self._settings.fallback_model,
            first_token_seconds=self._settings.first_token_seconds,
        )
