"""Signal extraction: turn raw job postings into scored, explainable buying signals for a compliance vendor."""
import re
from dataclasses import dataclass

from .connectors.base import Posting

SECURITY_ROLE = re.compile(
    r"\b(ciso|information security|infosec|security (engineer|officer|analyst|manager|lead|architect|compliance)|"
    r"compliance (manager|officer|analyst|lead)|grc|data protection|dpo|privacy (officer|counsel|manager)|isms)\b", re.I)
FRAMEWORKS = {
    "iso_27001": (re.compile(r"\bISO[\s/-]*27001\b", re.I), 25.0, "ISO 27001"),
    "soc2": (re.compile(r"\bSOC[\s-]*2\b", re.I), 25.0, "SOC 2"),
    "tisax": (re.compile(r"\bTISAX\b", re.I), 25.0, "TISAX"),
    "nis2": (re.compile(r"\bNIS[\s-]*2\b", re.I), 15.0, "NIS 2"),
}
ENTERPRISE_SALES = re.compile(r"\b(enterprise|strategic) (account executive|sales|account manager)|account executive.*enterprise", re.I)
AUTOMOTIVE = re.compile(r"\b(automotive|OEM|tier[\s-]*1 supplier|car manufacturer)\b", re.I)

EU = {"AT","BE","BG","HR","CY","CZ","DK","EE","FI","FR","DE","GR","HU","IE","IT","LV","LT","LU","MT","NL","PL","PT","RO","SK","SI","ES","SE","CH","NO"}


@dataclass(frozen=True)
class Signal:
    kind: str
    weight: float
    evidence: str
    evidence_key: str
    url: str = ""
    snippet: str = ""


def _snip(rx, text: str, width: int = 120) -> str:
    m = rx.search(text or "")
    return text[max(0, m.start() - width): m.end() + width].strip() if m else ""


def extract_job_signals(postings: list[Posting]) -> list[Signal]:
    out: list[Signal] = []
    for p in postings:
        if SECURITY_ROLE.search(p.title):
            out.append(Signal("security_hiring", 30, f"Hiring: {p.title}", p.url or p.title, p.url))
        for kind, (rx, weight, label) in FRAMEWORKS.items():
            if rx.search(p.text) or rx.search(p.title):
                out.append(Signal(f"framework_{kind}", weight, f"'{p.title}' mentions {label}",
                                  f"{kind}:{p.url or p.title}", p.url, _snip(rx, p.text)))
        if ENTERPRISE_SALES.search(p.title):
            out.append(Signal("enterprise_selling", 10, f"Hiring enterprise sales: {p.title}", p.url or p.title, p.url))
        if AUTOMOTIVE.search(p.title) or (AUTOMOTIVE.search(p.text) and SECURITY_ROLE.search(p.title)):
            out.append(Signal("automotive_fit", 10, f"Automotive context in '{p.title}' (TISAX relevance)", f"auto:{p.url or p.title}", p.url))
    return out


def firmographic_signals(country: str | None, open_roles: int) -> list[Signal]:
    out = []
    if country and country.upper() in EU:
        out.append(Signal("eu_hq", 10, f"EU/EEA-based ({country.upper()}): GDPR/NIS 2/TISAX regime applies", "eu_hq"))
    if open_roles >= 20:
        out.append(Signal("growth", 10, f"{open_roles} open roles: scaling fast, customers start asking for certificates", "growth"))
    return out
