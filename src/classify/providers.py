"""HTTP calls to the LLM providers. Nothing outside this file knows their APIs.

Each provider offers ``complete_json(system, user, schema)`` and raises
``ProviderError`` for every failure. Only the standard library is used.
"""

from __future__ import annotations

import http.client
import json
import os
import time
import urllib.error
import urllib.request

from src.classify.env import load_env

TIMEOUT = 120
USER_AGENT = "pdf-text-extractor/1.0"

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"


class ProviderError(Exception):
    """A failed call.

    ``kind`` is ``rate`` (slow down), ``temporary`` (worth one retry),
    ``fatal`` (bad key or model: stop using this provider) or ``bad``
    (this request or its reply was unusable).
    """

    def __init__(self, message: str, kind: str = "bad", retry_after: float | None = None):
        super().__init__(message)
        self.kind = kind
        self.retry_after = retry_after


class TokenBudget:
    """Tracks a tokens-per-minute allowance from the service's reply headers.

    The allowance refills steadily, so before a request we can work out how
    long to wait for it to fit, instead of sending it and being refused.
    """

    def __init__(self, limit: int, clock=time.monotonic) -> None:
        self.limit = limit
        self.remaining = float(limit)
        self.clock = clock
        self.at = clock()

    def available(self) -> float:
        refilled = (self.clock() - self.at) * self.limit / 60
        return min(self.limit, self.remaining + refilled)

    def delay(self, tokens: float) -> float:
        """Seconds until a request of about ``tokens`` fits."""
        short = min(tokens, self.limit) - self.available()
        return max(0.0, short * 60 / self.limit)

    def spend(self, tokens: float) -> None:
        self.remaining = max(0.0, self.available() - tokens)
        self.at = self.clock()

    def observe(self, headers) -> None:
        """Replace our estimate with the service's own figures."""
        try:
            remaining = float(headers.get("x-ratelimit-remaining-tokens"))
            limit = int(headers.get("x-ratelimit-limit-tokens"))
        except (AttributeError, TypeError, ValueError):
            return
        if limit > 0:
            self.limit, self.remaining, self.at = limit, remaining, self.clock()


def _post(url: str, headers: dict, body: dict, observe=None) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT, **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            if observe:
                observe(response.headers)
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        try:
            detail = json.loads(detail)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            pass
        message = f"HTTP {exc.code}: {' '.join(str(detail).split())[:300]}"
        if exc.code == 429:
            try:
                wait = float(exc.headers.get("retry-after"))
            except (TypeError, ValueError):
                wait = None
            raise ProviderError(message, "rate", wait) from None
        if exc.code in (401, 403, 404) or "API key" in message:
            raise ProviderError(message, "fatal") from None
        if exc.code >= 500:
            raise ProviderError(message, "temporary") from None
        raise ProviderError(message) from None
    except (OSError, http.client.HTTPException) as exc:
        raise ProviderError(f"could not reach the service: {exc}", "temporary") from None
    except ValueError:
        raise ProviderError("the service did not return JSON", "temporary") from None


def _parse(text: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError:
        raise ProviderError("the model's reply was not valid JSON") from None
    if not isinstance(data, dict):
        raise ProviderError("the model's reply was not a JSON object")
    return data


class Gemini:
    name = "gemini"
    max_batch = 25
    min_interval = 4.0  # seconds between calls, to stay under per-minute limits

    def __init__(self, key: str, model: str) -> None:
        self.key = key
        self.model = model

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        reply = _post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            {"x-goog-api-key": self.key, "Api-Revision": "2026-05-20"},
            {
                "model": self.model,
                "system_instruction": system,
                "input": user,
                "store": False,
                "response_format": {
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": schema,
                },
            },
        )
        status = reply.get("status")
        if status != "completed":
            raise ProviderError(f"the model did not finish (status: {status})")
        text = "".join(
            part.get("text", "")
            for step in reply.get("steps") or []
            if step.get("type") == "model_output"
            for part in step.get("content") or []
            if part.get("type") == "text"
        )
        return _parse(text)


class Groq:
    name = "groq"
    max_batch = 10  # the free plan allows few tokens per minute
    min_interval = 2.0
    tokens_per_minute = 8000  # until the first reply tells us the real limit
    reply_allowance = 1500    # tokens the answer and reasoning may use
    reasoning_effort = ""     # "low" spends fewer tokens; "" is the default
    temperature = None

    def __init__(self, key: str, model: str) -> None:
        self.key = key
        self.model = model
        self.budget = TokenBudget(self.tokens_per_minute)

    def _estimate(self, system: str, user: str, schema: dict) -> float:
        # Roughly four characters to a token.
        return (len(system) + len(user) + len(json.dumps(schema))) / 4 + self.reply_allowance

    def delay(self, system: str, user: str, schema: dict) -> float:
        return self.budget.delay(self._estimate(system, user, schema))

    def complete_json(self, system: str, user: str, schema: dict) -> dict:
        self.budget.spend(self._estimate(system, user, schema))
        effort = {}
        if self.reasoning_effort and self.model.startswith("openai/gpt-oss"):
            effort = {"reasoning_effort": self.reasoning_effort}
        try:
            reply = self._send(system, user, schema, effort)
        except ProviderError as exc:
            if not effort or "reasoning_effort" not in str(exc):
                raise
            self.reasoning_effort = ""  # not accepted: carry on without it
            reply = self._send(system, user, schema, {})
        try:
            choice = reply["choices"][0]
            text = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("the reply had no message") from None
        if choice.get("finish_reason") == "length":
            raise ProviderError("the model's reply was cut off")
        return _parse(text or "")

    def _send(self, system: str, user: str, schema: dict, extra: dict) -> dict:
        return _post(
            "https://api.groq.com/openai/v1/chat/completions",
            {"Authorization": f"Bearer {self.key}"},
            {
                **extra,
                **({} if self.temperature is None else {"temperature": self.temperature}),
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "response_format": {
                    "type": "json_schema",
                    "json_schema": {"name": "reply", "strict": True, "schema": schema},
                },
            },
            observe=self.budget.observe,
        )


def configured_providers() -> list:
    """The providers that have a key, main one first."""
    load_env()
    found = []
    if os.environ.get("GEMINI_API_KEY"):
        model = os.environ.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
        found.append(Gemini(os.environ["GEMINI_API_KEY"], model))
    if os.environ.get("GROQ_API_KEY"):
        model = os.environ.get("GROQ_MODEL") or DEFAULT_GROQ_MODEL
        found.append(Groq(os.environ["GROQ_API_KEY"], model))
    return found
