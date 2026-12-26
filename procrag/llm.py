"""Groq chat client with a disk cache, so an interrupted evaluation continues where it stopped."""
import hashlib
import json
import os
import re
import time
from pathlib import Path

from .guards import parse_json


class DailyLimit(RuntimeError):
    """The free daily quota is used up. Everything so far is cached: run the same command again later."""


class Groq:
    def __init__(self, cache_dir: Path | None = None, model: str | None = None):
        from groq import Groq as Client
        self.client = Client(max_retries=0, timeout=90)
        self.model = model or os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
        self.cache_dir = cache_dir
        self.tokens = 0

    def json(self, system: str, user: str) -> dict:
        key = hashlib.sha256(json.dumps([self.model, system, user]).encode()).hexdigest()[:24]
        cached = self.cache_dir / f"{key}.json" if self.cache_dir else None
        if cached and cached.exists():
            return json.loads(cached.read_text(encoding="utf-8"))
        reply = parse_json(self._call(system, user))
        if cached:
            cached.parent.mkdir(parents=True, exist_ok=True)
            cached.write_text(json.dumps(reply, ensure_ascii=False), encoding="utf-8")
        return reply

    def _call(self, system: str, user: str) -> str:
        import groq
        extra = {"reasoning_effort": "low"} if "gpt-oss" in self.model else {}
        for attempt in range(8):
            try:
                reply = self.client.chat.completions.create(
                    model=self.model, temperature=0, max_completion_tokens=2000, response_format={"type": "json_object"},
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": user}], **extra)
                self.tokens += reply.usage.total_tokens
                return reply.choices[0].message.content or ""
            except groq.RateLimitError as e:
                if "per day" in str(e).lower():
                    raise DailyLimit(str(e)) from e
                wait = float(e.response.headers.get("retry-after") or 20)
                time.sleep(min(wait, 60) + 1)
            except groq.BadRequestError as e:
                # Groq rejects a reply that is not valid JSON and returns what the model wrote
                failed = re.search(r"failed_generation", str(e))
                if not failed or attempt >= 2:
                    raise ValueError("The model could not produce valid JSON") from e
            except (groq.APIConnectionError, groq.InternalServerError):
                time.sleep(2 ** attempt)
        raise RuntimeError("Groq did not answer after 8 attempts")
