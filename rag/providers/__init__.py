from rag.providers.base import ModelProvider


def get_provider(name: str) -> ModelProvider:
    if name == "gemini":
        from rag.providers.gemini import GeminiProvider

        return GeminiProvider()
    if name == "anthropic":
        from rag.providers.anthropic import AnthropicProvider

        return AnthropicProvider()
    if name == "huggingface":
        from rag.providers.huggingface import HuggingFaceProvider

        return HuggingFaceProvider()
    if name == "azure_openai":
        from rag.providers.azure_openai import AzureOpenAIProvider

        return AzureOpenAIProvider()
    if name == "fake":
        from rag.providers.fake import FakeProvider

        return FakeProvider()
    raise ValueError(f"unknown provider: {name}")
