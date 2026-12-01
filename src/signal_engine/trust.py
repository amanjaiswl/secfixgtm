"""Find public evidence that a company ALREADY holds a certificate (trust/security pages).
Polite: robots.txt respected, max a few pages per company, short timeouts."""
import logging
import re
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

from .connectors.ats import strip_html

log = logging.getLogger("signal_engine.trust")
UA = "signal-engine/0.1 (portfolio project)"
CERT = re.compile(r"(ISO[\s/-]*(?:IEC[\s-]*)?27001|SOC[\s-]*2(?:\s*Type\s*(?:II|2|I|1))?|TISAX)", re.I)
LINK = re.compile(r'href="([^"#]+)"[^>]*>([^<]{0,80})', re.I)
LINK_HINT = re.compile(r"trust|security|compliance|certif", re.I)
GUESSES = ["/security", "/trust", "/trust-center", "/en/security"]
TRUST_HOSTS = ("trust.", "security.")
MAX_PAGES = 4


def snippets(text: str, rx=CERT, width: int = 140, limit: int = 4) -> list[str]:
    out = []
    for m in rx.finditer(text):
        s = text[max(0, m.start() - width): m.end() + width].strip()
        if not any(s[:60] in o for o in out):
            out.append(s)
        if len(out) >= limit:
            break
    return out


def _allowed(client: httpx.Client, url: str, cache: dict) -> bool:
    base = "{0.scheme}://{0.netloc}".format(urlparse(url))
    if base not in cache:
        rp = RobotFileParser()
        try:
            r = client.get(base + "/robots.txt")
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
        except httpx.HTTPError:
            rp.parse([])
        cache[base] = rp
    return cache[base].can_fetch(UA, url)


def _get(client, url, robots) -> str | None:
    if not _allowed(client, url, robots):
        return None
    try:
        r = client.get(url)
        if r.status_code == 200 and "html" in r.headers.get("content-type", ""):
            return r.text
    except httpx.HTTPError:
        pass
    return None


def check_trust(domain: str, client: httpx.Client | None = None) -> dict:
    """Returns {pages_checked: [...], evidence: [{url, snippet}]}. Evidence = cert mentioned on own site."""
    own = client is None
    client = client or httpx.Client(timeout=10.0, follow_redirects=True, headers={"User-Agent": UA})
    robots: dict = {}
    checked, evidence = [], []
    try:
        home = f"https://{domain}/"
        candidates = []
        html = _get(client, home, robots)
        if html:
            for href, label in LINK.findall(html):
                if LINK_HINT.search(href) or LINK_HINT.search(label):
                    u = urljoin(home, href)
                    host = urlparse(u).hostname or ""
                    if host.endswith(domain) and u not in candidates:
                        candidates.append(u)
        candidates = candidates[:3] + [f"https://{domain}{g}" for g in GUESSES] + [f"https://{h}{domain}/" for h in TRUST_HOSTS]
        seen = set()
        for url in candidates:
            if len(checked) >= MAX_PAGES or url in seen:
                continue
            seen.add(url)
            page = _get(client, url, robots)
            if page is None:
                continue
            checked.append(url)
            for s in snippets(strip_html(page)):
                evidence.append({"url": url, "snippet": s})
    finally:
        if own:
            client.close()
    return {"pages_checked": checked, "evidence": evidence[:6]}
