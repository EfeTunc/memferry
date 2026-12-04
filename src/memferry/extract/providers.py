"""LLM provider abstraction: Anthropic, OpenAI and Ollama (fully local).

Each provider takes a system prompt, a user prompt and a JSON schema, and returns the
model's JSON text. Network access happens only inside ``complete``; nothing is sent
anywhere until the CLI has shown a cost estimate and the user has agreed.
"""

from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar


class ProviderError(Exception):
    pass


@dataclass(frozen=True)
class Price:
    input_per_mtok: float
    output_per_mtok: float


class Provider(ABC):
    name: ClassVar[str]
    default_model: ClassVar[str]
    local: ClassVar[bool] = False
    prices: ClassVar[dict[str, Price]] = {}

    def __init__(self, model: str | None = None) -> None:
        self.model = model or self.default_model

    @property
    def price(self) -> Price | None:
        if self.local:
            return Price(0.0, 0.0)
        return self.prices.get(self.model)

    @abstractmethod
    def complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        """Return the model's JSON answer as text."""


class AnthropicProvider(Provider):
    name = "anthropic"
    default_model = "claude-opus-5-5"
    # USD per million tokens, Anthropic first-party API (cached Nov 2026).
    prices: ClassVar[dict[str, Price]] = {
        "claude-opus-5-5": Price(4.0, 20.0),
        "claude-sonnet-5-5": Price(2.0, 10.0),
        "claude-haiku-5-5": Price(0.10, 0.50),
        "claude-fable-5-2": Price(8.0, 40.0),
    }
    # Models that accept server-side refusal fallbacks.
    _FALLBACK_MODELS: ClassVar[set[str]] = {
        "claude-opus-5-5",
        "claude-sonnet-5-5",
        "claude-fable-5-2",
        "claude-fable-5-1",
        "claude-opus-5",
    }

    def complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        try:
            import anthropic
        except ImportError as e:
            raise ProviderError(
                "The Anthropic provider needs the 'anthropic' package: "
                "pipx inject memferry anthropic  (or pip install 'memferry[anthropic]')"
            ) from e
        client = anthropic.Anthropic()  # ANTHROPIC_API_KEY or an `ant auth login` profile
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 16000,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"format": {"type": "json_schema", "schema": schema}},
        }
        try:
            if self.model in self._FALLBACK_MODELS:
                response = client.beta.messages.create(
                    **kwargs, betas=["server-side-fallback-2026-07-01"], fallbacks="default"
                )
            else:
                response = client.messages.create(**kwargs)
        except anthropic.AuthenticationError as e:
            raise ProviderError(
                "Anthropic rejected the credentials. Run `ant auth login` or set ANTHROPIC_API_KEY."
            ) from e
        except anthropic.NotFoundError as e:
            raise ProviderError(f"Unknown Anthropic model {self.model!r}") from e
        except anthropic.RateLimitError as e:
            raise ProviderError("Anthropic rate limit hit after retries; try again later") from e
        except anthropic.APIStatusError as e:
            raise ProviderError(f"Anthropic API error {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise ProviderError("Could not reach the Anthropic API") from e
        if response.stop_reason == "refusal":
            raise ProviderError("The model declined this chunk (refusal)")
        if response.stop_reason == "max_tokens":
            raise ProviderError("The answer was cut off (max_tokens)")
        return next((b.text for b in response.content if b.type == "text"), "")


class OpenAIProvider(Provider):
    name = "openai"
    default_model = "gpt-5-mini"
    prices: ClassVar[dict[str, Price]] = {}  # unknown here; pass --price to get an estimate

    def complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        try:
            import openai
        except ImportError as e:
            raise ProviderError(
                "The OpenAI provider needs the 'openai' package: "
                "pipx inject memferry openai  (or pip install 'memferry[openai]')"
            ) from e
        client = openai.OpenAI()  # OPENAI_API_KEY
        try:
            response = client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
                response_format={
                    "type": "json_schema",
                    "json_schema": {"name": "memories", "schema": schema, "strict": True},
                },
            )
        except openai.OpenAIError as e:
            raise ProviderError(f"OpenAI API error: {e}") from e
        return response.choices[0].message.content or ""


class OllamaProvider(Provider):
    name = "ollama"
    default_model = "llama3.1"
    local = True

    def complete(self, system: str, user: str, schema: dict[str, Any]) -> str:
        import httpx

        host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
        if not host.startswith("http"):
            host = f"http://{host}"
        try:
            r = httpx.post(
                f"{host}/api/chat",
                json={
                    "model": self.model,
                    "stream": False,
                    "format": schema,
                    "options": {"temperature": 0},
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
                timeout=600,
            )
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise ProviderError(
                f"Could not talk to Ollama at {host} ({e}). Is `ollama serve` running and "
                f"is the model pulled (`ollama pull {self.model}`)?"
            ) from e
        data = r.json()
        content = (data.get("message") or {}).get("content")
        if not isinstance(content, str):
            raise ProviderError(f"Unexpected Ollama response: {json.dumps(data)[:200]}")
        return content


PROVIDERS: dict[str, type[Provider]] = {
    p.name: p for p in (AnthropicProvider, OpenAIProvider, OllamaProvider)
}


def get_provider(name: str, model: str | None = None) -> Provider:
    try:
        return PROVIDERS[name](model)
    except KeyError:
        raise ProviderError(
            f"Unknown provider {name!r}; choose from {', '.join(PROVIDERS)}"
        ) from None
