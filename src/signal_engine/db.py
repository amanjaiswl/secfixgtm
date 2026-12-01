"""Central data model. SQLAlchemy Core so the same code runs on SQLite (default) and Postgres."""
from sqlalchemy import (JSON, Column, DateTime, Float, ForeignKey, Integer, MetaData, String, Table, Text,
                        UniqueConstraint, create_engine, func)

md = MetaData()

companies = Table(
    "companies", md,
    Column("id", Integer, primary_key=True),
    Column("domain", String(255), nullable=False, unique=True),  # entity key: normalized domain
    Column("name", String(255), nullable=False),
    Column("country", String(2)),
    Column("ats", String(32)),
    Column("ats_slug", String(128)),
    Column("open_roles", Integer, default=0),
    Column("last_ingested_at", DateTime),
)

signals = Table(
    "signals", md,
    Column("id", Integer, primary_key=True),
    Column("company_id", Integer, ForeignKey("companies.id"), nullable=False, index=True),
    Column("kind", String(64), nullable=False),
    Column("weight", Float, nullable=False),
    Column("evidence", Text, nullable=False),      # human-readable "why"
    Column("evidence_key", String(255), nullable=False),  # stable id (e.g. job url) -> idempotent re-ingest
    Column("url", Text),
    Column("snippet", Text),                       # text around the match, fed to the LLM as evidence
    Column("detected_at", DateTime, server_default=func.now()),
    UniqueConstraint("company_id", "kind", "evidence_key", name="uq_signal"),
)

scores = Table(
    "scores", md,
    Column("company_id", Integer, ForeignKey("companies.id"), primary_key=True),
    Column("score", Float, nullable=False),
    Column("tier", String(1), nullable=False),
    Column("reasons", JSON, nullable=False),
    Column("brief", Text),
    Column("cert_status", String(16)),      # certified | in_progress | no_evidence | unknown
    Column("assessment", JSON),
    Column("computed_at", DateTime, server_default=func.now()),
)

runs = Table(
    "runs", md,
    Column("id", Integer, primary_key=True),
    Column("started_at", DateTime, server_default=func.now()),
    Column("finished_at", DateTime),
    Column("status", String(16), default="running"),
    Column("stats", JSON),
)

sync_log = Table(
    "sync_log", md,
    Column("company_id", Integer, ForeignKey("companies.id"), primary_key=True),
    Column("hubspot_id", String(64)),
    Column("payload_hash", String(64)),
    Column("status", String(16)),
    Column("synced_at", DateTime, server_default=func.now()),
)


llm_cache = Table(
    "llm_cache", md,
    Column("key", String(64), primary_key=True),  # sha256(model + prompt): identical input never billed twice
    Column("model", String(64)),
    Column("response", Text, nullable=False),
    Column("created_at", DateTime, server_default=func.now()),
)

kv = Table("kv", md, Column("key", String(64), primary_key=True), Column("value", Text))


def get_engine(url: str):
    if url.startswith("sqlite:///"):
        import os
        os.makedirs(os.path.dirname(url.removeprefix("sqlite:///")) or ".", exist_ok=True)
    return create_engine(url, future=True)


def init_db(engine) -> None:
    md.create_all(engine)
