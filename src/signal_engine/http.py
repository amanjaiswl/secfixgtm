"""One HTTP client for the whole project: timeouts, retries with backoff, 429 handling, logging."""
import logging
import random
import time

import httpx

log = logging.getLogger("signal_engine.http")
RETRY_STATUS = {429, 500, 502, 503, 504}


def request(client: httpx.Client, method: str, url: str, *, retries: int = 4, **kw) -> httpx.Response:
    """Retry on network errors and 429/5xx. Honors Retry-After. Raises on final failure."""
    for attempt in range(retries + 1):
        try:
            r = client.request(method, url, **kw)
            if r.status_code not in RETRY_STATUS:
                return r
            wait = _retry_after(r) or _backoff(attempt)
            log.warning("retryable status", extra={"url": url, "status": r.status_code, "wait_s": round(wait, 1), "attempt": attempt})
        except (httpx.TransportError, httpx.TimeoutException) as e:
            wait = _backoff(attempt)
            log.warning("transport error", extra={"url": url, "error": repr(e), "wait_s": round(wait, 1), "attempt": attempt})
        if attempt == retries:
            break
        time.sleep(wait)
    raise RuntimeError(f"{method} {url} failed after {retries + 1} attempts")


def _backoff(attempt: int) -> float:
    return min(30.0, 0.5 * 2**attempt) + random.uniform(0, 0.25)


def _retry_after(r: httpx.Response) -> float | None:
    try:
        return min(60.0, float(r.headers["Retry-After"]))
    except (KeyError, ValueError):
        return None
