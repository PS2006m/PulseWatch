"""Tables of the monitoring database. Shared by the monitors, checker and notifier services (each of which
reaches them through its own, differently privileged, database role)."""

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .clock import new_id, now

# Monitor states
PENDING_REVIEW, REJECTED, SUSPENDED = "PENDING_REVIEW", "REJECTED", "SUSPENDED"
UNKNOWN, UP, DOWN, PAUSED = "UNKNOWN", "UP", "DOWN", "PAUSED"
ACTIVE_STATES = (UNKNOWN, UP, DOWN)

DT = DateTime(timezone=True)


class Base(DeclarativeBase):
    pass


class Monitor(Base):
    __tablename__ = "monitors"
    __table_args__ = (UniqueConstraint("user_id", "url", name="uq_monitor_user_url"), Index("ix_monitors_user", "user_id"))
    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    user_id: Mapped[str] = mapped_column(String(32))  # owned by the identity service; not a foreign key
    name: Mapped[str] = mapped_column(String(60))
    url: Mapped[str] = mapped_column(String(2048))
    paused: Mapped[bool] = mapped_column(Boolean, default=False)
    state: Mapped[str] = mapped_column(String(16), default=PENDING_REVIEW, index=True)
    state_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    state_since: Mapped[datetime] = mapped_column(DT, default=now)
    created_at: Mapped[datetime] = mapped_column(DT, default=now)
    last_checked_at: Mapped[datetime | None] = mapped_column(DT, nullable=True)
    last_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(32), nullable=True)
    vet_attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_vet_at: Mapped[datetime | None] = mapped_column(DT, nullable=True)
    last_reputation_at: Mapped[datetime | None] = mapped_column(DT, nullable=True)
    alerted_state: Mapped[str | None] = mapped_column(String(8), nullable=True)  # last state we emailed (DOWN / UP)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DT, nullable=True)
    inconclusive_streak: Mapped[int] = mapped_column(Integer, default=0)


class Check(Base):
    __tablename__ = "checks"
    __table_args__ = (Index("ix_checks_monitor_at", "monitor_id", "at"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    monitor_id: Mapped[str] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(DT, default=now)
    ok: Mapped[bool] = mapped_column(Boolean)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)


class Incident(Base):
    __tablename__ = "incidents"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    monitor_id: Mapped[str] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"), index=True)
    started_at: Mapped[datetime] = mapped_column(DT, default=now)
    ended_at: Mapped[datetime | None] = mapped_column(DT, nullable=True)
    cause: Mapped[str] = mapped_column(String(200), default="")


class CheckRollup(Base):
    __tablename__ = "check_rollups"
    monitor_id: Mapped[str] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"), primary_key=True)
    hour: Mapped[datetime] = mapped_column(DT, primary_key=True)
    total: Mapped[int] = mapped_column(Integer)
    ok_count: Mapped[int] = mapped_column(Integer)
    avg_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    p95_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class RateEvent(Base):
    __tablename__ = "rate_events"
    __table_args__ = (Index("ix_rate_key_at", "key", "at"),)
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(200))
    at: Mapped[datetime] = mapped_column(DT, default=now)


class SchedulerState(Base):
    __tablename__ = "scheduler_state"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_tick_at: Mapped[datetime | None] = mapped_column(DT, nullable=True)
    last_rollup_at: Mapped[datetime | None] = mapped_column(DT, nullable=True)
    last_reputation_at: Mapped[datetime | None] = mapped_column(DT, nullable=True)
    last_checks_at: Mapped[datetime | None] = mapped_column(DT, nullable=True)


class Outbox(Base):
    """Transactional outbox: an alert is written in the same transaction as the state change, then delivered
    (and retried) by the notifier. It holds a user id, never an email address."""

    __tablename__ = "outbox"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(32), index=True)
    monitor_id: Mapped[str | None] = mapped_column(ForeignKey("monitors.id", ondelete="CASCADE"), nullable=True, index=True)
    subject: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(8), default="other")  # 'down' rows reset alerted_state if they expire
    created_at: Mapped[datetime] = mapped_column(DT, default=now)
    sent_at: Mapped[datetime | None] = mapped_column(DT, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime] = mapped_column(DT, default=now)
