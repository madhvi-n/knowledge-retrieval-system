from core.providers.base import ModelProvider


def get_provider(name: str) -> ModelProvider:
    if name == "gemini":
        from core.providers.gemini import GeminiProvider

        return GeminiProvider()
    if name == "anthropic":
        from core.providers.anthropic import AnthropicProvider

        return AnthropicProvider()
    if name == "huggingface":
        from core.providers.huggingface import HuggingFaceProvider

        return HuggingFaceProvider()
    if name == "azure_openai":
        from core.providers.azure_openai import AzureOpenAIProvider

        return AzureOpenAIProvider()
    if name == "fake":
        from core.providers.fake import FakeProvider

        return FakeProvider()
    raise ValueError(f"unknown provider: {name}")
