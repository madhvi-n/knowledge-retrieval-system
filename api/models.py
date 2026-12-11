"""The model providers the API uses. Built on first use, so the app starts without model keys."""

from api.config import Settings
from core.providers import get_provider
from core.providers.azure_openai import AzureOpenAIProvider
from core.providers.base import ModelProvider
from core.providers.failover import FailoverProvider


class ModelHub:
    def __init__(
        self, settings: Settings, primary: ModelProvider | None = None, secondary: ModelProvider | None = None
    ):
        self._settings, self._primary, self._secondary = settings, primary, secondary

    def _build(self, name: str) -> ModelProvider:
        if name == "azure_openai":
            return AzureOpenAIProvider(self._settings.azure_openai_endpoint, self._settings.azure_openai_key)
        return get_provider(name)

    def embedder(self) -> ModelProvider:
        """Embeds questions. Always the provider that built the index."""
        if self._primary is None:
            self._primary = self._build(self._settings.model_provider)
        return self._primary

    def answerer(self) -> ModelProvider:
        """A provider for one answer: the primary, with the secondary behind it when one is configured."""
        primary = self.embedder()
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
