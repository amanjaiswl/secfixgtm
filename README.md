# Signal Engine

**Problem.** A compliance-automation vendor (built with Secfix's market in mind: ISO 27001, SOC 2, TISAX, NIS 2) needs reps to call companies that *need* a certificate now. Naive signals are misleading: a job ad that says "ISO 27001" often means the company is **already certified**, which makes it a dead new-logo lead. Reps lose hours checking each company by hand.

**Solution.** A pipeline that finds companies showing compliance demand. It then checks their own website for existing certificates, and Gemini Flash classifies each one as *already certified*, *pursuing certification* or *no public certificate*. Every claim must quote real evidence. The result is a ranked "who to call today and why" list, written into HubSpot.

```
Greenhouse/Lever/Ashby ─► normalize + dedupe ─► demand signals ─► score ─► shortlist (top 15)
 (public job APIs)          (domain = key)       (security hiring,           │
                                                  ISO/SOC2/TISAX/NIS2,       ▼
                                                  EU, growth)          own-site trust pages (robots.txt respected)
                                                                             │
                                                                             ▼
                          HubSpot (batch, budgeted) ◄── rescore ◄── Gemini Flash judge + grounding check
                          Slack digest                              (rules fallback)
```

## Real output (live run, 45 EU companies)
- **Pushed down as already certified** (found on their own sites): commercetools, Celonis, Parloa, Staffbase, Glia, Pliant.
- **Surfaced as pursuing certification**, each with a quote. Ledger: *"Manage the ISO 27001 programme and prepare SOC 2 readiness."* GetYourGuide: *"…plus ISO 27001 readiness."*

**HubSpot quota, measured:** first sync of 10 companies = 16 API calls (5 property setups, 10 searches, 1 batch create). Second sync = **0 calls** (all unchanged). Read-back from HubSpot confirmed all 10 with score, tier, cert status and brief.

## Design decisions
| Concern | Decision |
|---|---|
| LLM hallucination | Gemini must return verbatim quotes; `assess.grounded()` checks each one against the collected evidence, otherwise the rule-based result is used |
| LLM cost | Flash only (Pro rejected at startup); only the top 15 accounts; responses cached by input hash; per-run call cap; circuit breaker on permanent errors |
| HubSpot free-tier quota | Hard cap on calls per run (`HUBSPOT_MAX_CALLS`, default 30); unchanged accounts cost 0 calls (payload hash); known ids cached so search runs only once per company; batch create/update; properties created once |
| Correlated signals | One ad naming ISO 27001 + SOC 2 is one piece of evidence, so framework mentions share a cap |
| Explainability | Every point in a score has a reason string the rep sees |
| Failures | Retries with backoff and `Retry-After`; one transaction per company; one bad source gives a `partial` run, not a crash; every run recorded in `runs` |
| Politeness | Public APIs only; robots.txt respected; max 4 pages per company |

## Run it
```bash
uv sync
cp .env.example .env              # add GEMINI_API_KEY and HUBSPOT_TOKEN (a HubSpot service key, or a private-app token on older accounts)
uv run signal-engine run --dry-run   # everything except HubSpot writes
uv run signal-engine run             # live
uv run signal-engine sync           # push scored accounts to HubSpot only (no ingest, no LLM)
uv run signal-engine top -n 10
uv run pytest -q                     # 19 tests, no network
```
HubSpot service-key scopes: `crm.objects.companies.read`, `crm.objects.companies.write`, `crm.schemas.companies.read`, `crm.schemas.companies.write`.


<img width="735" height="332" alt="image" src="https://github.com/user-attachments/assets/deac5fee-6a6f-40bf-81db-75bf4ec74954" />


## Limits / next
- Trust centers rendered only by JavaScript (some Vanta/SafeBase pages) can't be read, so "no public certificate" means *none found*, not *none exists*.
- The seed list is hand-picked and includes some companies larger than Secfix's SMB target. Next: headcount bands and a real company source.
- Next: routing to reps, HubSpot follow-up tasks, a webhook receiver, a labelled eval set for the judge, a scheduled daily run with failure alerts.
