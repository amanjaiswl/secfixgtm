import argparse
import json
import logging
import sys

from . import assess, db, digest, hubspot, logging_setup, pipeline
from .config import load_settings
from .llm import Gemini

log = logging.getLogger("signal_engine.cli")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="signal-engine")
    p.add_argument("--log-level", default="INFO")
    sub = p.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="ingest -> assess top accounts -> rescore -> HubSpot sync -> digest")
    run.add_argument("--seed", default="data/seed_companies.csv")
    run.add_argument("--limit", type=int, help="only the first N seed companies")
    run.add_argument("--assess", type=int, default=15, help="how many top accounts get trust-page + Gemini assessment")
    run.add_argument("--top", type=int, default=10, help="how many accounts go to HubSpot and the digest")
    run.add_argument("--dry-run", action="store_true", help="no HubSpot writes; print what would be sent")
    run.add_argument("--no-llm", action="store_true", help="skip Gemini, use rule-based assessment")
    sy = sub.add_parser("sync", help="push already-scored accounts from the DB to HubSpot (no ingest, no LLM)")
    sy.add_argument("--top", type=int, default=10)
    sy.add_argument("--dry-run", action="store_true")
    top = sub.add_parser("top", help="show ranked accounts from the DB")
    top.add_argument("-n", type=int, default=10)
    args = p.parse_args(argv)

    logging_setup.setup(args.log_level)
    cfg = load_settings()
    engine = db.get_engine(cfg.database_url)
    db.init_db(engine)

    if args.cmd == "top":
        print(digest.render(pipeline.top_accounts(engine, args.n)))
        return 0

    if args.cmd == "sync":
        final = [a for a in pipeline.top_accounts(engine, None, tiers="ABC") if a.get("assessment")][: args.top]
        hs = hubspot.HubSpot(cfg.hubspot_token, max_calls=cfg.hubspot_max_calls, dry_run=args.dry_run)
        res = hubspot.sync(engine, hs, final)
        print(json.dumps({**res, "accounts": len(final), "mode": "dry-run" if hs.dry_run else "live",
                          "budget": cfg.hubspot_max_calls}, indent=2))
        return 1 if res["failed"] else 0

    stats = pipeline.run_ingest(engine, args.seed, args.limit)
    shortlist = pipeline.top_accounts(engine, args.assess, tiers="ABC")
    llm = Gemini(None if args.no_llm else cfg.gemini_api_key, cfg.gemini_model, engine, max_calls=args.assess)
    assess.run_assessments(engine, shortlist, llm)
    pipeline.rescore_all(engine, [a["id"] for a in shortlist])
    assessed = {a["id"] for a in shortlist}
    final = [a for a in pipeline.top_accounts(engine, None, tiers="ABC") if a["id"] in assessed][: args.top]

    hs = hubspot.HubSpot(cfg.hubspot_token, max_calls=cfg.hubspot_max_calls, dry_run=args.dry_run)
    sync_stats = hubspot.sync(engine, hs, final)
    text = digest.render(final)
    posted = digest.post_slack(cfg.slack_webhook_url, text)
    print(text)
    summary = {
        "ingest": {k: v for k, v in stats.items() if k != "errors"},
        "gemini": {"model": cfg.gemini_model, "enabled": llm.enabled, "api_calls": llm.calls, "cache_hits": llm.cache_hits},
        "assessment_sources": {s: sum(1 for a in shortlist if a["assessment"]["source"] == s) for s in ("gemini", "rules")},
        "hubspot": {**sync_stats, "mode": "dry-run" if hs.dry_run else "live", "budget": cfg.hubspot_max_calls},
        "slack_posted": posted,
    }
    print(json.dumps(summary, indent=2), file=sys.stderr)
    return 1 if stats["status"] == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
