import httpx
import pytest
from sqlalchemy import select

from signal_engine import db, hubspot, pipeline
from signal_engine.connectors.base import Posting
from signal_engine.dedupe import normalize_domain
from signal_engine.http import request
from signal_engine.scoring import score_company
from signal_engine.signals import extract_job_signals, firmographic_signals


def P(title, text=""):
    return Posting(title=title, url=f"https://x/{title}", location="Berlin", department="", text=text)


def test_normalize_domain():
    assert normalize_domain("https://www.Celonis.com/careers") == "celonis.com"
    assert normalize_domain("n26.com") == "n26.com"
    assert normalize_domain("") == ""


def test_signal_extraction():
    sigs = extract_job_signals([
        P("Senior Security GRC Manager", "You will own ISO 27001 and SOC 2."),
        P("Account Executive, Enterprise"),
        P("Launch Vehicle Structures Engineer", "rockets"),  # must NOT count as automotive
        P("Backend Engineer", "we like tests"),
    ])
    kinds = {s.kind for s in sigs}
    assert {"security_hiring", "framework_iso_27001", "framework_soc2", "enterprise_selling"} <= kinds
    assert "automotive_fit" not in kinds


def test_firmographics():
    assert {s.kind for s in firmographic_signals("DE", 25)} == {"eu_hq", "growth"}
    assert firmographic_signals("US", 3) == []


def test_scoring_caps_correlated_frameworks_and_explains():
    sigs = [dict(kind="security_hiring", weight=30, evidence="Hiring CISO"),
            dict(kind="framework_iso_27001", weight=25, evidence="mentions ISO 27001"),
            dict(kind="framework_soc2", weight=25, evidence="mentions SOC 2"),
            dict(kind="framework_tisax", weight=25, evidence="mentions TISAX")]
    score, tier, reasons = score_company(sigs)
    assert score == 54.2 and tier == "B"        # raw 30 + framework group capped at 35 = 65 -> 65/120
    assert reasons[0].startswith("+30 Hiring CISO")
    assert score_company([])[1] == "C"


def test_http_retries_then_succeeds(monkeypatch):
    monkeypatch.setattr("signal_engine.http.time.sleep", lambda s: None)
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(429 if calls["n"] < 3 else 200, headers={"Retry-After": "0"}, json={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(handler)) as c:
        assert request(c, "GET", "https://t/").json() == {"ok": True}
    assert calls["n"] == 3


def test_http_gives_up(monkeypatch):
    monkeypatch.setattr("signal_engine.http.time.sleep", lambda s: None)
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503))) as c:
        with pytest.raises(RuntimeError):
            request(c, "GET", "https://t/", retries=2)


@pytest.fixture
def engine(tmp_path):
    e = db.get_engine(f"sqlite:///{tmp_path}/t.db")
    db.init_db(e)
    return e


def test_company_upsert_is_idempotent(engine):
    row = dict(name="Acme", domain="acme.com", country="DE", ats="lever", slug="acme")
    with engine.begin() as conn:
        a = pipeline.upsert_company(conn, row, 3)
        b = pipeline.upsert_company(conn, row, 5)
        assert a == b
        pipeline.save_signals(conn, a, extract_job_signals([P("CISO")]))
        pipeline.save_signals(conn, a, extract_job_signals([P("CISO")]))  # re-ingest: no duplicates
        n = len(conn.execute(select(db.signals)).all())
    assert n == 1


def test_one_failing_source_does_not_kill_the_run(engine, tmp_path, monkeypatch):
    seed = tmp_path / "seed.csv"
    seed.write_text("name,domain,country,ats,slug\nGood,good.com,DE,lever,good\nBad,bad.com,DE,lever,bad\n")

    class Fake:
        ats = "lever"

        def fetch(self, client, slug):
            if slug == "bad":
                raise RuntimeError("boom")
            return [P("Information Security Officer")]

    monkeypatch.setitem(pipeline.CONNECTORS, "lever", Fake())
    stats = pipeline.run_ingest(engine, str(seed))
    assert (stats["ok"], stats["failed"], stats["status"]) == (1, 1, "partial")
    assert "bad.com" in stats["errors"]
    assert pipeline.top_accounts(engine, tiers="ABC")[0]["domain"] == "good.com"
