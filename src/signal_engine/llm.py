"""Gemini Flash client: JSON output, response cache in the DB, call counter. Flash-only is enforced in config."""
import hashlib
import json
import logging

import httpx
from sqlalchemy import insert, select

from . import db
from .http import request

log = logging.getLogger("signal_engine.llm")


class Gemini:
    def __init__(self, api_key: str | None, model: str, engine, max_calls: int = 20, client: httpx.Client | None = None):
        self.api_key, self.model, self.engine, self.max_calls = api_key, model, engine, max_calls
        self.client = client or httpx.Client(timeout=60.0)
        self.calls = 0
        self.cache_hits = 0
        self.disabled_reason: str | None = None  # circuit breaker for permanent errors (bad model/key)

    @property
    def enabled(self) -> bool:
        return bool(self.api_key)

    def json(self, system: str, prompt: str) -> dict | None:
        """Return parsed JSON or None (disabled, over budget, or error). Cached by exact input."""
        if not self.enabled or self.disabled_reason:
            return None
        key = hashlib.sha256(f"{self.model}\n{system}\n{prompt}".encode()).hexdigest()
        with self.engine.connect() as conn:
            hit = conn.execute(select(db.llm_cache.c.response).where(db.llm_cache.c.key == key)).scalar()
        if hit:
            self.cache_hits += 1
            return json.loads(hit)
        if self.calls >= self.max_calls:
            log.warning("gemini call budget reached, skipping", extra={"max_calls": self.max_calls})
            return None
        self.calls += 1
        try:
            r = request(self.client, "POST",
                        f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                        headers={"x-goog-api-key": self.api_key, "Content-Type": "application/json"},
                        json={"systemInstruction": {"parts": [{"text": system}]},
                              "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                              "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json",
                                                   "maxOutputTokens": 8192}})
            if r.status_code in (400, 401, 403, 404):
                self.disabled_reason = f"{r.status_code}: {r.text[:200]}"
                log.error("gemini permanent error; disabling LLM for this run", extra={"status": r.status_code, "body": r.text[:300]})
                return None
            if r.status_code != 200:
                log.error("gemini error", extra={"status": r.status_code, "body": r.text[:300]})
                return None
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            data = json.loads(text)
        except Exception as e:
            log.error("gemini call failed", extra={"error": repr(e)})
            return None
        with self.engine.begin() as conn:
            conn.execute(insert(db.llm_cache).values(key=key, model=self.model, response=json.dumps(data)))
        return data
