from core.providers.base import ModelProvider


def get_provider(name: str) -> ModelProvider:
    if name == "gemini":
        from core.providers.gemini import GeminiProvider

        return GeminiProvider()
    if name == "fake":
        from core.providers.fake import FakeProvider

        return FakeProvider()
    raise ValueError(f"unknown provider: {name}")
