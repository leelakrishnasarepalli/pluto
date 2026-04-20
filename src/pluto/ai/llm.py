from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.error import URLError
from urllib.request import Request, urlopen

from pluto.preferences.engine import PreferencesEngine


class LLMError(RuntimeError):
    """Raised when a provider cannot satisfy a request."""


class LLMProvider(Protocol):
    name: str

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: str = "text",
        temperature: float = 0.0,
    ) -> str:
        ...


def _post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    request = Request(url, data=data, headers=headers, method="POST")
    try:
        with urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
            return json.loads(body)
    except URLError as exc:  # pragma: no cover - network dependent
        raise LLMError(str(exc)) from exc
    except json.JSONDecodeError as exc:  # pragma: no cover - defensive guard
        raise LLMError("LLM response was not valid JSON.") from exc


@dataclass(slots=True)
class OpenAILLM:
    model: str = "gpt-5-mini"
    base_url: str = "https://api.openai.com/v1"
    api_key: str | None = None
    timeout: float = 30.0
    name: str = "openai"

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: str = "text",
        temperature: float = 0.0,
    ) -> str:
        api_key = self.api_key or os.environ.get("OPENAI_API_KEY") or os.environ.get("PLUTO_OPENAI_API_KEY")
        if not api_key:
            raise LLMError("OpenAI API key is not configured.")

        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        # Prefer Chat Completions for broad compatibility; fall back to Responses for newer models.
        try:
            return self._complete_chat(messages, response_format=response_format, temperature=temperature, headers=headers)
        except LLMError as exc:
            lowered = str(exc).lower()
            if "http error 400" not in lowered and "http error 404" not in lowered:
                raise
            return self._complete_responses(messages, response_format=response_format, temperature=temperature, headers=headers)

    def _complete_chat(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: str,
        temperature: float,
        headers: dict[str, str],
    ) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        if temperature not in (0, 0.0):
            payload["temperature"] = temperature
        if response_format == "json":
            payload["response_format"] = {"type": "json_object"}
        response = _post_json(
            f"{self.base_url.rstrip('/')}/chat/completions",
            payload,
            headers,
            self.timeout,
        )
        choices = response.get("choices", [])
        if not choices:
            raise LLMError("OpenAI response did not include any choices.")
        message = choices[0].get("message", {})
        if not isinstance(message, dict):
            raise LLMError("OpenAI response did not include a message payload.")
        content = message.get("content")
        if not isinstance(content, str):
            raise LLMError("OpenAI response did not include text content.")
        return content

    def _complete_responses(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: str,
        temperature: float,
        headers: dict[str, str],
    ) -> str:
        input_items: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            content = message.get("content")
            if not isinstance(role, str) or not isinstance(content, str):
                continue
            input_items.append(
                {
                    "role": role,
                    "content": [{"type": "input_text", "text": content}],
                }
            )

        payload: dict[str, Any] = {
            "model": self.model,
            "input": input_items,
        }
        if temperature not in (0, 0.0):
            payload["temperature"] = temperature
        if response_format == "json":
            payload["text"] = {"format": {"type": "json_object"}}

        response = _post_json(
            f"{self.base_url.rstrip('/')}/responses",
            payload,
            headers,
            self.timeout,
        )
        output_text = response.get("output_text")
        if isinstance(output_text, str) and output_text.strip():
            return output_text
        if isinstance(output_text, list):
            joined = "\n".join(item for item in output_text if isinstance(item, str) and item.strip()).strip()
            if joined:
                return joined

        output = response.get("output")
        if isinstance(output, list):
            text_parts: list[str] = []
            for item in output:
                if not isinstance(item, dict):
                    continue
                content_items = item.get("content")
                if not isinstance(content_items, list):
                    continue
                for content_item in content_items:
                    if not isinstance(content_item, dict):
                        continue
                    text_value = content_item.get("text")
                    if isinstance(text_value, str) and text_value.strip():
                        text_parts.append(text_value)
            if text_parts:
                return "\n".join(text_parts).strip()
        raise LLMError("OpenAI response did not include text content.")


@dataclass(slots=True)
class PreferencesAwareLLM:
    provider: LLMProvider
    preferences: PreferencesEngine
    system_prefix: str = (
        "Pluto preferences and learned behavior from preferences.md. "
        "Use this as persistent context for tone, priorities, and recurring habits. "
        "If it mentions repeated checks, stable workflows, or explicit preferences, reflect that in your answer when relevant."
    )

    @property
    def name(self) -> str:
        return f"{self.provider.name}+preferences"

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        response_format: str = "text",
        temperature: float = 0.0,
    ) -> str:
        preference_text = self.preferences.read_text().strip()
        augmented_messages = list(messages)
        if preference_text:
            augmented_messages = [
                {
                    "role": "system",
                    "content": f"{self.system_prefix}\n\n{preference_text}",
                }
            ] + augmented_messages
        return self.provider.complete(
            augmented_messages,
            response_format=response_format,
            temperature=temperature,
        )


def default_llm() -> OpenAILLM:
    openai_model = os.environ.get("PLUTO_OPENAI_MODEL", "gpt-5-mini")
    openai_url = os.environ.get("PLUTO_OPENAI_BASE_URL", "https://api.openai.com/v1")
    openai_timeout = _float_env("PLUTO_OPENAI_TIMEOUT", default=30.0)
    openai_key = os.environ.get("PLUTO_OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY")
    return OpenAILLM(model=openai_model, base_url=openai_url, api_key=openai_key, timeout=openai_timeout)


def _float_env(name: str, *, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default
