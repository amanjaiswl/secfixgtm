"""Transparent scoring: per-kind caps, plus a shared cap for compliance-framework mentions (they are
correlated: one job ad naming ISO 27001 and SOC 2 is one piece of evidence, not two).
Reasons are returned so a rep sees *why* an account ranks where it does."""
from collections import defaultdict

CAPS = {"security_hiring": 35, "framework_iso_27001": 25, "framework_soc2": 25, "framework_tisax": 25,
        "framework_nis2": 15, "enterprise_selling": 10, "automotive_fit": 10, "eu_hq": 10, "growth": 10,
        # from the certification assessment: the point of the whole project
        "cert_certified": -45, "cert_in_progress": 20, "cert_gap": 15}
GROUP_CAPS = {"framework": 35}
# Best realistic case: security hiring + frameworks + pursuing cert + EU + growth + enterprise sales.
# Raw points are scaled to 0-100 against this so strong accounts don't all tie at 100.
MAX_RAW = 35 + 35 + 20 + 10 + 10 + 10
TIERS = ((55, "A"), (30, "B"), (0, "C"))


def score_company(signals: list[dict]) -> tuple[float, str, list[str]]:
    """signals: [{kind, weight, evidence}] -> (score 0-100, tier, reasons sorted by contribution)."""
    by_kind: dict[str, list[dict]] = defaultdict(list)
    for s in signals:
        by_kind[s["kind"]].append(s)
    rows = []  # (points, kind, reason)
    for kind, items in by_kind.items():
        total_w = sum(i["weight"] for i in items)
        cap = CAPS.get(kind, 10)
        pts = max(total_w, cap) if cap < 0 else min(total_w, cap)
        extra = f" (+{len(items) - 1} more)" if len(items) > 1 else ""
        rows.append([pts, kind, items[0]["evidence"] + extra])
    rows.sort(key=lambda r: -abs(r[0]))
    used: dict[str, float] = defaultdict(float)
    out, total = [], 0.0
    for pts, kind, reason in rows:
        group = kind.split("_", 1)[0]
        cap = GROUP_CAPS.get(group)
        if cap is not None:
            pts = max(0.0, min(pts, cap - used[group]))
            used[group] += pts
        if pts != 0:
            total += pts
            out.append(f"{pts:+.0f} {reason}")
    total = round(max(0.0, min(100.0, total * 100 / MAX_RAW)), 1)
    tier = next(t for threshold, t in TIERS if total >= threshold)
    return total, tier, out
