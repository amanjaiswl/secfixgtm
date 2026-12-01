import re
from urllib.parse import urlparse


def normalize_domain(value: str) -> str:
    """'https://www.Celonis.com/careers' -> 'celonis.com'. The domain is our entity key."""
    v = (value or "").strip().lower()
    if "//" not in v:
        v = "//" + v
    host = urlparse(v).hostname or ""
    return re.sub(r"^www\.", "", host)
