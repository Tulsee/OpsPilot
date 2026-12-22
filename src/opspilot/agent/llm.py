"""Local model provider. Errors carry a short code, never prompts or server messages."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Protocol

import httpx
from ollama import Client, ResponseError


@dataclass(frozen=True)
class Limits:
    context_tokens: int
    output_tokens: int
    timeout_seconds: float


class ModelError(RuntimeError):
    """model_unavailable | model_timeout | model_error"""


class Provider(Protocol):
    name: str
    last_usage: dict[str, int]

    def generate(
        self, messages: list[dict[str, str]], schema: dict[str, Any], limits: Limits
    ) -> str: ...


class OllamaProvider:
    def __init__(self, base_url: str, model: str) -> None:
        self.base_url, self.name = base_url, model
        self.last_usage: dict[str, int] = {}
        self.last_seconds = 0.0

    def generate(
        self, messages: list[dict[str, str]], schema: dict[str, Any], limits: Limits
    ) -> str:
        started = time.perf_counter()
        try:
            client = Client(host=self.base_url, timeout=limits.timeout_seconds)
            r = client.chat(
                model=self.name, messages=messages, format=schema, stream=False, think=False,
                options={
                    "temperature": 0, "seed": 42, "num_ctx": limits.context_tokens,
                    "num_predict": limits.output_tokens,
                },
            )  # fmt: skip
        except httpx.ConnectTimeout:
            raise ModelError("model_unavailable") from None
        except httpx.TimeoutException:
            raise ModelError("model_timeout") from None
        except (ConnectionError, httpx.TransportError):
            raise ModelError("model_unavailable") from None
        except ResponseError:
            raise ModelError("model_error") from None
        finally:
            self.last_seconds = time.perf_counter() - started
        self.last_usage = {
            "prompt_tokens": r.prompt_eval_count or 0,
            "output_tokens": r.eval_count or 0,
        }
        return r.message.content or ""

    def available(self) -> bool:
        try:
            names = {x.model for x in Client(host=self.base_url, timeout=3).list().models}
        except Exception:
            return False
        return self.name in names or f"{self.name}:latest" in names
