import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str
    hubspot_token: str | None
    gemini_api_key: str | None
    gemini_model: str
    slack_webhook_url: str | None
    hubspot_max_calls: int


def load_settings() -> Settings:
    # tiny .env reader so there is no extra dependency; real env vars win
    if os.path.exists(".env"):
        for line in open(".env"):
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                if v.strip():
                    os.environ.setdefault(k.strip(), v.strip())
    model = os.getenv("GEMINI_MODEL") or "gemini-3.8-flash"
    if "flash" not in model.lower() or "pro" in model.lower():
        raise SystemExit(f"GEMINI_MODEL={model!r}: only Flash models are allowed (cost guard).")
    return Settings(
        database_url=os.getenv("DATABASE_URL") or "sqlite:///data/signal.db",
        hubspot_token=os.getenv("HUBSPOT_TOKEN") or None,
        gemini_api_key=os.getenv("GEMINI_API_KEY") or None,
        gemini_model=model,
        slack_webhook_url=os.getenv("SLACK_WEBHOOK_URL") or None,
        hubspot_max_calls=int(os.getenv("HUBSPOT_MAX_CALLS") or 30),
    )
