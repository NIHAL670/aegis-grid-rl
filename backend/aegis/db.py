"""Persistence (SQLAlchemy 2.0). SQLite for local dev/tests, PostgreSQL in Compose."""

import datetime as dt
import uuid

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, String,
                        Text, create_engine, event)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker


def utcnow():
    return dt.datetime.now(dt.timezone.utc)


def new_id():
    return uuid.uuid4().hex


class Base(DeclarativeBase):
    pass


class Experiment(Base):
    __tablename__ = "experiments"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    owner: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(200))
    config: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    total: Mapped[int] = mapped_column(Integer, default=0)
    done: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Episode(Base):
    __tablename__ = "episodes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    owner: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(16))  # "simulation" | "experiment"
    sim_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    experiment_id: Mapped[str | None] = mapped_column(ForeignKey("experiments.id"), nullable=True, index=True)
    agent: Mapped[str] = mapped_column(String(64), index=True)
    family: Mapped[str] = mapped_column(String(64), index=True)
    seed: Mapped[str | None] = mapped_column(String(24), nullable=True)  # NULL for hidden seeds
    hidden_set: Mapped[str | None] = mapped_column(String(64), nullable=True)
    hidden_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="finished")
    steps: Mapped[int] = mapped_column(Integer, default=0)
    reason: Mapped[str | None] = mapped_column(String(16), nullable=True)
    env_score: Mapped[int | None] = mapped_column(String(32), nullable=True)  # untrusted
    verified_score: Mapped[str | None] = mapped_column(String(32), nullable=True)
    verified_cost: Mapped[str | None] = mapped_column(String(32), nullable=True)
    verdict: Mapped[str | None] = mapped_column(String(16), nullable=True)
    collapsed: Mapped[bool] = mapped_column(Boolean, default=False)
    unserved_mwh: Mapped[int] = mapped_column(Integer, default=0)
    shed_mwh: Mapped[int] = mapped_column(Integer, default=0)
    demand_mwh: Mapped[int] = mapped_column(Integer, default=0)
    cascade_steps: Mapped[int] = mapped_column(Integer, default=0)
    lines_tripped: Mapped[int] = mapped_column(Integer, default=0)
    invalid_steps: Mapped[int] = mapped_column(Integer, default=0)
    wall_s: Mapped[float] = mapped_column(Float, default=0.0)
    commitment: Mapped[str | None] = mapped_column(String(64), nullable=True)
    final_chain: Mapped[str | None] = mapped_column(String(64), nullable=True)
    actions: Mapped[list] = mapped_column(JSON)
    trace: Mapped[list] = mapped_column(JSON)    # per-step env chain hashes + rewards
    frames: Mapped[list] = mapped_column(JSON)
    static: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class VerificationReport(Base):
    __tablename__ = "verification_reports"
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    requested_by: Mapped[str] = mapped_column(String(64))
    episode_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(24))  # episode | submission | determinism
    verdict: Mapped[str] = mapped_column(String(16))
    issues: Mapped[list] = mapped_column(JSON)
    score: Mapped[str | None] = mapped_column(String(32), nullable=True)
    details: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ConfigEntry(Base):
    __tablename__ = "config"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class Database:
    def __init__(self, url):
        kw = {}
        if url.startswith("sqlite"):
            kw["connect_args"] = {"check_same_thread": False}
        self.url = url
        self.engine = create_engine(url, future=True, pool_pre_ping=True, **kw)
        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _pragma(conn, _):
                cur = conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()
        self.Session = sessionmaker(self.engine, expire_on_commit=False, future=True)
        Base.metadata.create_all(self.engine)

    @property
    def backend(self):
        return self.engine.dialect.name

    def ping(self):
        from sqlalchemy import text
        with self.engine.connect() as c:
            c.execute(text("SELECT 1"))
        return True
