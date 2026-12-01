"""Ingest -> normalize/dedupe -> signals -> score. Each company is isolated: one failing source never kills the run."""
import csv
import logging
from datetime import datetime, timezone

import httpx
from sqlalchemy import delete, insert, select, update
from sqlalchemy.dialects import postgresql, sqlite

from . import db
from .connectors.ats import CONNECTORS
from .dedupe import normalize_domain
from .scoring import score_company
from .signals import extract_job_signals, firmographic_signals

log = logging.getLogger("signal_engine.pipeline")


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def load_seed(path: str) -> list[dict]:
    """Read the seed list; dedupe by normalized domain (last write wins)."""
    seen: dict[str, dict] = {}
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            row["domain"] = normalize_domain(row["domain"])
            if row["domain"]:
                seen[row["domain"]] = row
    return list(seen.values())


def upsert_company(conn, row: dict, open_roles: int) -> int:
    vals = dict(domain=row["domain"], name=row["name"], country=row.get("country"), ats=row.get("ats"),
                ats_slug=row.get("slug"), open_roles=open_roles, last_ingested_at=_now())
    existing = conn.execute(select(db.companies.c.id).where(db.companies.c.domain == row["domain"])).scalar()
    if existing:
        conn.execute(update(db.companies).where(db.companies.c.id == existing).values(**vals))
        return existing
    return conn.execute(insert(db.companies).values(**vals)).inserted_primary_key[0]


def save_signals(conn, company_id: int, sigs) -> None:
    """Replace the company's signals with the freshly detected set (stale signals disappear)."""
    conn.execute(delete(db.signals).where(db.signals.c.company_id == company_id))
    seen = set()
    for s in sigs:
        key = (s.kind, s.evidence_key)
        if key in seen:
            continue
        seen.add(key)
        conn.execute(insert(db.signals).values(company_id=company_id, kind=s.kind, weight=s.weight,
                                               evidence=s.evidence, evidence_key=s.evidence_key, url=s.url,
                                               snippet=s.snippet))


CERT_SIGNALS = {
    "certified": ("cert_certified", -45, "Already certified (own website): expansion lead, not new logo"),
    "in_progress": ("cert_in_progress", 20, "Actively pursuing certification: buying window open"),
    "no_evidence": ("cert_gap", 15, "Security/enterprise demand but no public certificate"),
}


def rescore(conn, company_id: int) -> tuple[float, str]:
    rows = [dict(r) for r in conn.execute(select(db.signals.c.kind, db.signals.c.weight, db.signals.c.evidence)
                                          .where(db.signals.c.company_id == company_id)).mappings()]
    cur = conn.execute(select(db.scores.c.brief, db.scores.c.cert_status).where(db.scores.c.company_id == company_id)).first()
    status = cur.cert_status if cur else None
    if status in CERT_SIGNALS:
        kind, w, ev = CERT_SIGNALS[status]
        demand = any(r["kind"] in ("security_hiring", "enterprise_selling") for r in rows)
        if status != "no_evidence" or demand:
            rows.append(dict(kind=kind, weight=w, evidence=ev))
    score, tier, reasons = score_company(rows)
    if cur is None:
        conn.execute(insert(db.scores).values(company_id=company_id, score=score, tier=tier, reasons=reasons, computed_at=_now()))
    else:
        conn.execute(update(db.scores).where(db.scores.c.company_id == company_id)
                     .values(score=score, tier=tier, reasons=reasons, computed_at=_now()))
    return score, tier


def run_ingest(engine, seed_path: str, limit: int | None = None) -> dict:
    seeds = load_seed(seed_path)[:limit]
    with engine.begin() as conn:
        run_id = conn.execute(insert(db.runs).values(started_at=_now())).inserted_primary_key[0]
    stats = {"companies": len(seeds), "ok": 0, "failed": 0, "signals": 0, "errors": {}}
    with httpx.Client(timeout=httpx.Timeout(30.0), headers={"User-Agent": "signal-engine/0.1 (portfolio project)"}) as client:
        for row in seeds:
            try:
                conn_impl = CONNECTORS[row["ats"]]
                postings = conn_impl.fetch(client, row["slug"])
                sigs = extract_job_signals(postings) + firmographic_signals(row.get("country"), len(postings))
                with engine.begin() as conn:  # one transaction per company
                    cid = upsert_company(conn, row, len(postings))
                    save_signals(conn, cid, sigs)
                    rescore(conn, cid)
                stats["ok"] += 1
                stats["signals"] += len(sigs)
                log.info("ingested", extra={"domain": row["domain"], "roles": len(postings), "signals": len(sigs), "run_id": run_id})
            except Exception as e:  # isolate failures per company, keep going
                stats["failed"] += 1
                stats["errors"][row["domain"]] = repr(e)[:200]
                log.error("ingest failed", extra={"domain": row["domain"], "error": repr(e), "run_id": run_id})
    status = "ok" if stats["failed"] == 0 else ("partial" if stats["ok"] else "failed")
    with engine.begin() as conn:
        conn.execute(update(db.runs).where(db.runs.c.id == run_id).values(finished_at=_now(), status=status, stats=stats))
    stats["status"] = status
    return stats


def rescore_all(engine, company_ids) -> None:
    with engine.begin() as conn:
        for cid in company_ids:
            rescore(conn, cid)


def top_accounts(engine, n: int | None = 10, tiers: str = "AB") -> list[dict]:
    q = (select(db.companies.c.id, db.companies.c.name, db.companies.c.domain, db.companies.c.country,
                db.companies.c.open_roles, db.scores.c.score, db.scores.c.tier, db.scores.c.reasons, db.scores.c.brief,
                db.scores.c.cert_status, db.scores.c.assessment)
         .join(db.scores, db.scores.c.company_id == db.companies.c.id)
         .where(db.scores.c.tier.in_(list(tiers))).order_by(db.scores.c.score.desc(), db.companies.c.name))
    if n:
        q = q.limit(n)
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(q).mappings()]
