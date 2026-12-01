"""HubSpot sync, built to protect a free-tier quota:
- hard cap on API calls per run (BudgetExceeded stops the sync cleanly)
- change detection: unchanged accounts cost 0 calls
- known HubSpot ids are cached locally, so we only search for companies we have never synced
- batch create / batch update: 1 call per 100 companies
- custom properties created once, then remembered in the local kv table
- dry_run prints the payload and makes no calls"""
import hashlib
import json
import logging
import time

import httpx
from sqlalchemy import insert, select, update

from . import db
from .http import request

log = logging.getLogger("signal_engine.hubspot")
BASE = "https://api.hubapi.com"
PROPS = [
    ("signal_score", "Signal score", "number", "number"),
    ("signal_tier", "Signal tier", "string", "text"),
    ("signal_cert_status", "Signal cert status", "string", "text"),
    ("signal_reasons", "Signal reasons", "string", "textarea"),
    ("signal_brief", "Signal account brief", "string", "textarea"),
]
PROPS_VERSION = "v2"


class BudgetExceeded(Exception):
    pass


class HubSpot:
    def __init__(self, token: str | None, max_calls: int = 30, dry_run: bool = False, client: httpx.Client | None = None):
        self.dry_run = dry_run or not token
        self.max_calls = max_calls
        self.calls = 0
        self.client = client or httpx.Client(timeout=30.0)
        self.headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def _req(self, method: str, path: str, **kw) -> httpx.Response:
        if self.calls >= self.max_calls:
            raise BudgetExceeded(f"HubSpot call budget of {self.max_calls} reached")
        self.calls += 1
        r = request(self.client, method, BASE + path, headers=self.headers, retries=2, **kw)
        if r.status_code in (401, 403):
            raise PermissionError(f"HubSpot {r.status_code}: check token scopes. {r.text[:200]}")
        return r

    def ensure_properties(self, engine) -> None:
        if self.dry_run:
            return
        with engine.connect() as conn:
            if conn.execute(select(db.kv.c.value).where(db.kv.c.key == "hubspot_props")).scalar() == PROPS_VERSION:
                return
        for name, label, typ, field in PROPS:
            r = self._req("POST", "/crm/v3/properties/companies", json={
                "name": name, "label": label, "type": typ, "fieldType": field, "groupName": "companyinformation"})
            if r.status_code not in (200, 201, 409):
                r.raise_for_status()
        with engine.begin() as conn:
            conn.execute(db.kv.delete().where(db.kv.c.key == "hubspot_props"))
            conn.execute(insert(db.kv).values(key="hubspot_props", value=PROPS_VERSION))

    def find_by_domain(self, domain: str) -> str | None:
        time.sleep(0.25)  # search endpoint has a tighter per-second limit
        r = self._req("POST", "/crm/v3/objects/companies/search", json={
            "filterGroups": [{"filters": [{"propertyName": "domain", "operator": "EQ", "value": domain}]}],
            "properties": ["domain"], "limit": 1})
        r.raise_for_status()
        res = r.json().get("results", [])
        return res[0]["id"] if res else None

    def batch_create(self, props_list: list[dict]) -> list[str]:
        r = self._req("POST", "/crm/v3/objects/companies/batch/create",
                      json={"inputs": [{"properties": p} for p in props_list]})
        r.raise_for_status()
        by_domain = {x["properties"].get("domain"): x["id"] for x in r.json()["results"]}
        return [by_domain.get(p["domain"]) for p in props_list]

    def batch_update(self, items: list[tuple[str, dict]]) -> None:
        r = self._req("POST", "/crm/v3/objects/companies/batch/update",
                      json={"inputs": [{"id": hid, "properties": p} for hid, p in items]})
        r.raise_for_status()


def build_props(a: dict) -> dict:
    return {"domain": a["domain"], "name": a["name"], "signal_score": round(a["score"]), "signal_tier": a["tier"],
            "signal_cert_status": a.get("cert_status") or "unknown",
            "signal_reasons": "\n".join(a["reasons"])[:3000], "signal_brief": (a.get("brief") or "")[:3000]}


def _hash(props: dict) -> str:
    return hashlib.sha256(json.dumps(props, sort_keys=True).encode()).hexdigest()


def sync(engine, hs: HubSpot, accounts: list[dict]) -> dict:
    stats = {"created": 0, "updated": 0, "unchanged": 0, "dry_run": 0, "failed": 0, "api_calls": 0, "stopped": None}
    plan = []  # (account, props, hash, known_hubspot_id, had_row)
    with engine.connect() as conn:
        for a in accounts:
            props = build_props(a)
            h = _hash(props)
            prev = conn.execute(select(db.sync_log).where(db.sync_log.c.company_id == a["id"])).mappings().first()
            if prev and prev["status"] == "ok" and prev["payload_hash"] == h:
                stats["unchanged"] += 1
                continue
            known = prev["hubspot_id"] if prev and prev["status"] == "ok" else None
            plan.append((a, props, h, known, prev is not None))
    if hs.dry_run:
        for a, props, *_ in plan:
            log.info("dry-run payload", extra={"domain": a["domain"], "props": props})
        stats["dry_run"] = len(plan)
        return stats

    def record(a, hid, h, had_row):
        with engine.begin() as conn:
            vals = dict(hubspot_id=hid, payload_hash=h, status="ok")
            if had_row:
                conn.execute(update(db.sync_log).where(db.sync_log.c.company_id == a["id"]).values(**vals))
            else:
                conn.execute(insert(db.sync_log).values(company_id=a["id"], **vals))

    try:
        if plan:
            hs.ensure_properties(engine)
        to_update, to_create = [], []
        for a, props, h, known, had_row in plan:
            hid = known or hs.find_by_domain(a["domain"])  # search only for never-synced companies
            (to_update if hid else to_create).append((a, props, h, hid, had_row))
        for i in range(0, len(to_update), 100):
            chunk = to_update[i:i + 100]
            hs.batch_update([(hid, p) for _, p, _, hid, _ in chunk])
            for a, _, h, hid, had_row in chunk:
                record(a, hid, h, had_row)
            stats["updated"] += len(chunk)
        for i in range(0, len(to_create), 100):
            chunk = to_create[i:i + 100]
            ids = hs.batch_create([p for _, p, _, _, _ in chunk])
            for (a, _, h, _, had_row), hid in zip(chunk, ids):
                record(a, hid, h, had_row)
            stats["created"] += len(chunk)
    except BudgetExceeded as e:
        stats["stopped"] = str(e)
        log.error("hubspot budget reached; remaining accounts sync next run", extra={"calls": hs.calls})
    except Exception as e:
        stats["failed"] += 1
        stats["stopped"] = repr(e)[:300]
        log.error("hubspot sync failed", extra={"error": repr(e)})
    stats["api_calls"] = hs.calls
    return stats
