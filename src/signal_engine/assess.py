"""Certification assessment: is this a NEW-LOGO lead (needs a certificate) or already certified?
Gemini Flash judges from evidence we collected; every quote it returns is verified against that evidence
(grounding check). Without a key, or if the model output fails the check, a rule-based fallback is used."""
import logging
import re

from sqlalchemy import select, update

from . import db
from .llm import Gemini
from .trust import check_trust

log = logging.getLogger("signal_engine.assess")
STATUSES = {"certified", "in_progress", "no_evidence"}
PROGRESS = re.compile(r"(achiev|obtain|prepar|work(ing)? towards|pursu|implement|build(ing)? (our|an?) ISMS|"
                      r"lead (our|the) (ISO|SOC)|get(ting)? certified|first (ISO|SOC)|roll[- ]?out)", re.I)
HELD = re.compile(r"(certified|certification|compliant|attest|audited|report)", re.I)

SYSTEM = """You are a sales-research analyst at Secfix, a European compliance-automation vendor that helps SMBs get
ISO 27001, SOC 2, TISAX and NIS 2 ready. Decide whether a company is a NEW-LOGO opportunity.

Rules:
- Use ONLY the evidence provided. Never invent facts, people, numbers or certificates.
- status: "certified" if the company's OWN website states it holds ISO 27001/SOC 2/TISAX;
  "in_progress" if evidence shows they are pursuing/building toward one;
  "no_evidence" otherwise.
- Job ads saying "experience with ISO 27001" are NOT proof the company is certified.
- quotes: 1-3 short verbatim substrings copied exactly from the evidence that justify the status.
Return JSON: {"status": str, "frameworks_held": [str], "quotes": [str], "why_now": str,
"likely_pain": str, "opener": str (2 sentences, no fake personalization), "confidence": "high"|"medium"|"low"}"""


def build_evidence(job_snips: list[str], trust: dict) -> str:
    parts = ["JOB POSTING EVIDENCE:"] + [f"- {s}" for s in job_snips[:8]]
    parts.append("OWN-WEBSITE EVIDENCE (pages checked: %s):" % (", ".join(trust["pages_checked"]) or "none reachable"))
    parts += [f"- [{e['url']}] {e['snippet']}" for e in trust["evidence"]] or ["- no certificate mention found"]
    return "\n".join(parts)


def _norm(s: str) -> str:
    return re.sub(r"\W+", " ", s).lower().strip()


def grounded(quotes: list[str], evidence: str) -> bool:
    ev = _norm(evidence)
    return bool(quotes) and all(_norm(q) and _norm(q) in ev for q in quotes)


def rule_based(job_snips: list[str], trust: dict) -> dict:
    held = [e for e in trust["evidence"] if HELD.search(e["snippet"])]
    if held:
        return {"status": "certified", "quotes": [held[0]["snippet"][:160]], "source": "rules", "confidence": "medium"}
    prog = [s for s in job_snips if PROGRESS.search(s)]
    if prog:
        return {"status": "in_progress", "quotes": [prog[0][:160]], "source": "rules", "confidence": "low"}
    return {"status": "no_evidence", "quotes": [], "source": "rules", "confidence": "low"}


def assess_company(name: str, domain: str, job_snips: list[str], llm: Gemini, trust: dict | None = None) -> dict:
    trust = trust if trust is not None else check_trust(domain)
    evidence = build_evidence(job_snips, trust)
    base = rule_based(job_snips, trust)
    out = llm.json(SYSTEM, f"Company: {name} ({domain})\n\n{evidence}")
    if out and out.get("status") in STATUSES and grounded(out.get("quotes") or [], evidence):
        out["source"] = "gemini"
    else:
        if out:
            log.warning("gemini output rejected by grounding check", extra={"domain": domain, "status": out.get("status")})
        out = base
    out["trust_pages"] = trust["pages_checked"]
    out["trust_evidence"] = trust["evidence"]
    return out


def job_snippets(engine, company_id: int) -> list[str]:
    with engine.connect() as conn:
        rows = conn.execute(select(db.signals.c.evidence, db.signals.c.snippet)
                            .where(db.signals.c.company_id == company_id)).all()
    return [f"{ev}: \"{sn}\"" if sn else ev for ev, sn in rows][:10]


def run_assessments(engine, accounts: list[dict], llm: Gemini) -> None:
    for a in accounts:
        res = assess_company(a["name"], a["domain"], job_snippets(engine, a["id"]), llm)
        a["cert_status"], a["assessment"] = res["status"], res
        with engine.begin() as conn:
            conn.execute(update(db.scores).where(db.scores.c.company_id == a["id"])
                         .values(cert_status=res["status"], assessment=res,
                                 brief=format_brief(a["name"], res)))
        log.info("assessed", extra={"domain": a["domain"], "status": res["status"], "source": res["source"]})


def format_brief(name: str, r: dict) -> str:
    label = {"certified": "Already certified, so an expansion/upsell lead and not a new logo",
             "in_progress": "Actively pursuing certification: buying window open",
             "no_evidence": "No public certificate: need without solution"}[r["status"]]
    lines = [f"Status: {label} ({r.get('source')}, {r.get('confidence', '?')} confidence)"]
    quotes = [q for q in r.get("quotes") or [] if "no certificate mention found" not in q]
    if quotes:
        lines.append(f"Evidence: \"{quotes[0][:200]}\"")
    elif r["status"] == "no_evidence":
        lines.append(f"Evidence: checked {len(r.get('trust_pages') or [])} own-site page(s), no certificate claimed")
    for k, t in (("why_now", "Why now"), ("likely_pain", "Likely pain"), ("opener", "Opener")):
        if r.get(k):
            lines.append(f"{t}: {r[k]}")
    return "\n".join(lines)
