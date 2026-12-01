import json

import httpx
import pytest

from signal_engine import assess, db, hubspot, pipeline
from signal_engine.config import load_settings
from signal_engine.llm import Gemini
from signal_engine.scoring import score_company


@pytest.fixture
def engine(tmp_path):
    e = db.get_engine(f"sqlite:///{tmp_path}/t.db")
    db.init_db(e)
    return e


def company(engine, domain="acme.com"):
    with engine.begin() as conn:
        return pipeline.upsert_company(conn, dict(name="Acme", domain=domain, country="DE", ats="lever", slug="a"), 1)


# ---------- HubSpot: quota protection ----------
def hs_with(handler, **kw):
    return hubspot.HubSpot("pat-x", client=httpx.Client(transport=httpx.MockTransport(handler)), **kw)


def acct(cid, domain="acme.com", score=70.0):
    return dict(id=cid, name="Acme", domain=domain, score=score, tier="A", reasons=["+30 x"], brief=None, cert_status="no_evidence")


def test_hubspot_first_run_then_zero_calls_when_unchanged(engine):
    seen = []

    def handler(req):
        seen.append(req.url.path)
        if req.url.path.endswith("/search"):
            return httpx.Response(200, json={"results": []})
        if req.url.path.endswith("/batch/create"):
            body = json.loads(req.content)
            return httpx.Response(201, json={"results": [{"id": "9", "properties": {"domain": i["properties"]["domain"]}} for i in body["inputs"]]})
        return httpx.Response(201, json={})

    cid = company(engine)
    s1 = hubspot.sync(engine, hs_with(handler), [acct(cid)])
    assert s1["created"] == 1 and s1["api_calls"] == 1 + len(hubspot.PROPS) + 1  # search + props + batch create
    seen.clear()
    s2 = hubspot.sync(engine, hs_with(handler), [acct(cid)])
    assert s2["unchanged"] == 1 and s2["api_calls"] == 0 and seen == []
    # changed score: known id, no search, no property calls, one batch update
    s3 = hubspot.sync(engine, hs_with(handler), [acct(cid, score=90.0)])
    assert s3["updated"] == 1 and seen == ["/crm/v3/objects/companies/batch/update"]


def test_hubspot_budget_stops_cleanly(engine):
    handler = lambda req: httpx.Response(200, json={"results": []})
    ids = [company(engine, f"c{i}.com") for i in range(5)]
    s = hubspot.sync(engine, hs_with(handler, max_calls=3), [acct(c, f"c{i}.com") for i, c in enumerate(ids)])
    assert s["api_calls"] == 3 and "budget" in s["stopped"]


def test_hubspot_dry_run_makes_no_calls(engine):
    def boom(req):
        raise AssertionError("no network in dry run")
    s = hubspot.sync(engine, hs_with(boom, dry_run=True), [acct(company(engine))])
    assert s["dry_run"] == 1 and s["api_calls"] == 0


# ---------- Gemini: flash-only, cache, grounding ----------
def test_flash_only_guard(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-pro")
    with pytest.raises(SystemExit):
        load_settings()


def test_gemini_cache_means_one_call(engine):
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": '{"status": "no_evidence"}'}]}}]})

    g = Gemini("k", "gemini-2.5-flash", engine, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert g.json("sys", "p") == {"status": "no_evidence"}
    assert g.json("sys", "p") == {"status": "no_evidence"}
    assert calls["n"] == 1 and g.cache_hits == 1


def test_gemini_budget(engine):
    g = Gemini("k", "gemini-2.5-flash", engine, max_calls=0)
    assert g.json("s", "p") is None


class StubLLM:
    def __init__(self, out):
        self.out, self.enabled = out, True

    def json(self, system, prompt):
        return self.out


TRUST_CERT = {"pages_checked": ["https://acme.com/security"],
              "evidence": [{"url": "https://acme.com/security", "snippet": "Acme is ISO 27001 certified since 2022"}]}
TRUST_NONE = {"pages_checked": [], "evidence": []}


def test_grounding_rejects_hallucinated_quote():
    fake = {"status": "certified", "quotes": ["Acme holds SOC 2 Type II"], "confidence": "high"}
    r = assess.assess_company("Acme", "acme.com", ["Hiring: CISO"], StubLLM(fake), trust=TRUST_NONE)
    assert r["source"] == "rules" and r["status"] == "no_evidence"


def test_grounded_llm_answer_is_used():
    good = {"status": "certified", "quotes": ["ISO 27001 certified since 2022"], "confidence": "high", "opener": "Hi."}
    r = assess.assess_company("Acme", "acme.com", ["Hiring: CISO"], StubLLM(good), trust=TRUST_CERT)
    assert r["source"] == "gemini" and r["status"] == "certified"


def test_rules_fallback_detects_in_progress():
    r = assess.rule_based(['\'Security Lead\' mentions ISO 27001: "you will lead our ISO 27001 certification"'], TRUST_NONE)
    assert r["status"] == "in_progress"


# ---------- scoring: already-certified accounts drop ----------
def test_certified_penalty_and_floor():
    base = [dict(kind="security_hiring", weight=30, evidence="Hiring CISO")]
    s_gap, *_ = score_company(base + [dict(kind="cert_gap", weight=15, evidence="gap")])
    s_cert, _, reasons = score_company(base + [dict(kind="cert_certified", weight=-45, evidence="certified")])
    assert s_gap == 37.5 and s_cert == 0 and reasons[0].startswith("-45")


def test_gemini_circuit_breaker(engine):
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(404, json={"error": "model not found"})

    g = Gemini("k", "gemini-x-flash", engine, client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert g.json("s", "a") is None and g.json("s", "b") is None
    assert calls["n"] == 1
