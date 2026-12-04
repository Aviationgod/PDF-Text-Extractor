"""Send requests to the providers: pacing, retries and giving up."""

from __future__ import annotations

import time

from src.classify.providers import ProviderError

# A longer wait than this means a daily limit, not a per-minute one.
MAX_WAIT = 90.0
DEFAULT_RATE_WAIT = 30.0
# Per request: how long, and how often, to sit out per-minute limits.
MAX_TOTAL_WAIT = 300.0
MAX_RATE_RETRIES = 10


class Cancelled(Exception):
    """The user stopped the job."""


class Runner:
    """Holds what one job has learned about its providers."""

    def __init__(self, providers: list, cancelled=None, notify=None, sleep=time.sleep) -> None:
        self.providers = list(providers)
        self.disabled: dict[str, str] = {}
        self.errors: list[str] = []
        self.requests = 0
        self._cancelled = cancelled or (lambda: False)
        self._notify = notify or (lambda message: None)
        self._sleep = sleep
        self._last: dict[str, float] = {}

    def available(self) -> list:
        return [p for p in self.providers if p.name not in self.disabled]

    def check(self) -> None:
        if self._cancelled():
            raise Cancelled()

    def wait(self, seconds: float) -> None:
        """Sleep in short steps so that cancelling stays responsive."""
        while seconds > 0:
            self.check()
            step = min(seconds, 0.5)
            self._sleep(step)
            seconds -= step

    def _record(self, message: str) -> None:
        print(f"  ai: {message}", flush=True)
        if message not in self.errors:
            self.errors.append(message)

    def call(self, provider, system: str, user: str, schema: dict) -> dict | None:
        """One request to one provider, with retries. ``None`` if it failed."""
        rate_hits = temporary_hits = 0
        rate_waited = 0.0
        while provider.name not in self.disabled:
            self.check()
            last = self._last.get(provider.name)
            if last is not None:
                self.wait(provider.min_interval - (time.monotonic() - last))
            # Providers with a token allowance say how long until this fits.
            delay = getattr(provider, "delay", None)
            pause = delay(system, user, schema) if delay else 0.0
            if pause > 0:
                self._notify(f"pacing for {provider.name}'s token limit: {pause:.0f}s")
                self.wait(pause)
            self._last[provider.name] = time.monotonic()
            self.requests += 1
            self._notify(f"asking {provider.name}")
            try:
                return provider.complete_json(system, user, schema)
            except ProviderError as exc:
                if exc.kind != "rate":
                    self._record(f"{provider.name}: {exc}")
                if exc.kind == "fatal":
                    self.disabled[provider.name] = str(exc)
                elif exc.kind == "rate":
                    rate_hits += 1
                    wait = DEFAULT_RATE_WAIT if exc.retry_after is None else exc.retry_after
                    rate_waited += wait
                    daily = "per day" in str(exc).lower()
                    if daily or wait > MAX_WAIT or rate_waited > MAX_TOTAL_WAIT or rate_hits > MAX_RATE_RETRIES:
                        # Only a limit we give up on is a problem to report.
                        self._record(f"{provider.name}: {exc}")
                        self.disabled[provider.name] = "rate limit reached"
                    else:
                        print(f"  ai: {provider.name} asked us to wait {wait:.0f}s", flush=True)
                        self._notify(f"{provider.name} rate limit: waiting {wait:.0f}s")
                        self.wait(wait + 0.5)
                elif exc.kind == "temporary":
                    temporary_hits += 1
                    if temporary_hits > 1:
                        return None
                    self.wait(3.0)
                else:
                    return None
        return None
