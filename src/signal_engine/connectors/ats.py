"""Public, unauthenticated job-board APIs of Greenhouse, Lever and Ashby, behind one interface."""
import html
import re

import httpx

from ..http import request
from .base import Posting

_TAG = re.compile(r"<[^>]+>")


def strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", _TAG.sub(" ", html.unescape(html.unescape(s or "")))).strip()


class Greenhouse:
    ats = "greenhouse"

    def fetch(self, client: httpx.Client, slug: str) -> list[Posting]:
        r = request(client, "GET", f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", params={"content": "true"})
        r.raise_for_status()
        return [
            Posting(
                title=j.get("title", ""), url=j.get("absolute_url", ""),
                location=(j.get("location") or {}).get("name", ""),
                department=", ".join(d.get("name", "") for d in j.get("departments", []) or []),
                text=strip_html(j.get("content", "")),
            )
            for j in r.json().get("jobs", [])
        ]


class Lever:
    ats = "lever"

    def fetch(self, client: httpx.Client, slug: str) -> list[Posting]:
        r = request(client, "GET", f"https://api.lever.co/v0/postings/{slug}", params={"mode": "json"})
        r.raise_for_status()
        return [
            Posting(
                title=j.get("text", ""), url=j.get("hostedUrl", ""),
                location=(j.get("categories") or {}).get("location", "") or "",
                department=(j.get("categories") or {}).get("team", "") or "",
                text=j.get("descriptionPlain") or strip_html(j.get("description", "")),
            )
            for j in r.json()
        ]


class Ashby:
    ats = "ashby"

    def fetch(self, client: httpx.Client, slug: str) -> list[Posting]:
        r = request(client, "GET", f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
        r.raise_for_status()
        return [
            Posting(
                title=j.get("title", ""), url=j.get("jobUrl", ""),
                location=j.get("location", "") or "", department=j.get("department", "") or "",
                text=j.get("descriptionPlain") or strip_html(j.get("descriptionHtml", "")),
            )
            for j in r.json().get("jobs", [])
        ]


CONNECTORS = {c.ats: c() for c in (Greenhouse, Lever, Ashby)}
