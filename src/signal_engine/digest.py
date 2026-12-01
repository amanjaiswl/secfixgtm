import logging

import httpx

from .http import request

log = logging.getLogger("signal_engine.digest")
BADGE = {"certified": "already certified", "in_progress": "PURSUING CERT", "no_evidence": "no public cert", None: "not assessed"}


def render(accounts: list[dict]) -> str:
    lines = ["*Who to call today and why*", ""]
    for i, a in enumerate(accounts, 1):
        lines.append(f"{i}. *{a['name']}* ({a['domain']}, {a['country']}): tier {a['tier']}, score {a['score']:.0f}, "
                     f"[{BADGE.get(a.get('cert_status'), a.get('cert_status'))}]")
        lines += [f"   {r}" for r in a["reasons"][:4]]
        if a.get("brief"):
            lines += ["   > " + ln for ln in a["brief"].splitlines()]
        lines.append("")
    return "\n".join(lines)


def post_slack(webhook: str | None, text: str) -> bool:
    if not webhook:
        return False
    with httpx.Client(timeout=15.0) as c:
        r = request(c, "POST", webhook, json={"text": text})
        r.raise_for_status()
    return True
