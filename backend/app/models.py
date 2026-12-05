from datetime import date, datetime, timezone
from uuid import uuid4
from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from .db import Base


def utcnow():
    return datetime.now(timezone.utc)


def uid():
    return str(uuid4())


class Document(Base):
    __tablename__ = 'documents'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    title: Mapped[str] = mapped_column(String(250))
    source_id: Mapped[str] = mapped_column(String(100), default='manual_upload')
    external_id: Mapped[str | None] = mapped_column(String(250))
    source_version: Mapped[str | None] = mapped_column(String(100))
    source_url: Mapped[str | None] = mapped_column(Text)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    raw_path: Mapped[str | None] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default='queued', index=True)
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[str | None] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processing_meta: Mapped[dict] = mapped_column(JSON, default=dict)


class Event(Base):
    __tablename__ = 'event_candidates'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    document_id: Mapped[str] = mapped_column(ForeignKey('documents.id'), index=True)
    event_type: Mapped[str] = mapped_column(String(50), index=True)
    inn: Mapped[str | None] = mapped_column(String(12), index=True)
    company_name: Mapped[str] = mapped_column(String(500))
    modality: Mapped[str] = mapped_column(String(30))
    verification: Mapped[str] = mapped_column(String(30), default='needs_review')
    entity_resolution: Mapped[str] = mapped_column(String(30), default='unresolved')
    facts: Mapped[dict] = mapped_column(JSON)
    evidence: Mapped[list] = mapped_column(JSON)
    issues: Mapped[list] = mapped_column(JSON)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Feedback(Base):
    __tablename__ = 'event_feedback'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    event_id: Mapped[str] = mapped_column(String(36), index=True)
    category: Mapped[str] = mapped_column(String(40))
    comment: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RadarAssessment(Base):
    __tablename__ = 'radar_assessments'
    event_id: Mapped[str] = mapped_column(ForeignKey('event_candidates.id', ondelete='CASCADE'), primary_key=True)
    lane: Mapped[str] = mapped_column(String(12), index=True)
    inn: Mapped[str | None] = mapped_column(String(12), index=True)
    identity: Mapped[dict] = mapped_column(JSON)
    issues: Mapped[list] = mapped_column(JSON)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class Notification(Base):
    __tablename__ = 'notifications'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    document_id: Mapped[str] = mapped_column(ForeignKey('documents.id'), index=True)
    kind: Mapped[str] = mapped_column(String(40), default='document_processed')
    payload: Mapped[dict] = mapped_column(JSON)
    state: Mapped[str] = mapped_column(String(20), default='pending', index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_retry_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WebhookReceipt(Base):
    __tablename__ = 'webhook_receipts'
    notification_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    payload: Mapped[dict] = mapped_column(JSON)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SourceState(Base):
    __tablename__ = 'source_states'
    source_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    checkpoint: Mapped[dict] = mapped_column(JSON, default=dict)
    coverage: Mapped[dict] = mapped_column(JSON, default=dict)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    failures: Mapped[int] = mapped_column(Integer, default=0)


class SourceRecord(Base):
    __tablename__ = 'source_records'
    __table_args__ = (
        UniqueConstraint('source_id', 'external_id', 'revision'),
        Index('ix_source_records_feed', 'source_id', 'observed_at', 'id'),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    source_id: Mapped[str] = mapped_column(String(40))
    external_id: Mapped[str] = mapped_column(String(250))
    revision: Mapped[int] = mapped_column(Integer)
    source_version: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(50), index=True)
    inn: Mapped[str | None] = mapped_column(String(12), index=True)
    title: Mapped[str] = mapped_column(String(250))
    text: Mapped[str] = mapped_column(Text)
    source_url: Mapped[str] = mapped_column(Text)
    fetch_url: Mapped[str] = mapped_column(Text)
    mime_type: Mapped[str] = mapped_column(String(120))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_as_of: Mapped[date | None] = mapped_column(Date)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    initial_snapshot: Mapped[bool]
    facts: Mapped[dict] = mapped_column(JSON)
    raw: Mapped[dict] = mapped_column(JSON)
    document_id: Mapped[str | None] = mapped_column(ForeignKey('documents.id'))


class RegistryRelease(Base):
    __tablename__ = 'registry_releases'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    as_of: Mapped[date] = mapped_column(Date, index=True)
    source_url: Mapped[str] = mapped_column(Text)
    schema_url: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    files_read: Mapped[int]
    files_total: Mapped[int]
    companies_read: Mapped[int]
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Company(Base):
    __tablename__ = 'registry_companies'
    __table_args__ = (Index('ix_registry_companies_lookup', 'release_id', 'name_key', 'region_code'),)
    release_id: Mapped[str] = mapped_column(ForeignKey('registry_releases.id', ondelete='CASCADE'), primary_key=True)
    inn: Mapped[str] = mapped_column(String(12), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    name_key: Mapped[str] = mapped_column(Text)
    ogrn: Mapped[str] = mapped_column(String(15))
    entity_type: Mapped[str] = mapped_column(String(30))
    region_code: Mapped[str | None] = mapped_column(String(3))
    okved_main: Mapped[str | None] = mapped_column(String(20))
    okved_reported: Mapped[str | None] = mapped_column(String(20))
    okved_additional: Mapped[list] = mapped_column(JSON)
    category: Mapped[str] = mapped_column(String(12))
    included_on: Mapped[date | None] = mapped_column(Date)
    xml_file: Mapped[str] = mapped_column(Text)
    record_id: Mapped[str] = mapped_column(Text)


class DebtRelease(Base):
    __tablename__ = 'debt_releases'
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    as_of: Mapped[date] = mapped_column(Date, index=True)
    published_on: Mapped[date] = mapped_column(Date)
    source_url: Mapped[str] = mapped_column(Text)
    schema_url: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    records_read: Mapped[int]


class DebtBalance(Base):
    __tablename__ = 'debt_balances'
    release_id: Mapped[str] = mapped_column(ForeignKey('debt_releases.id', ondelete='CASCADE'), primary_key=True)
    inn: Mapped[str] = mapped_column(String(12), primary_key=True)
    company_name: Mapped[str] = mapped_column(Text)
    total_kopecks: Mapped[int] = mapped_column(BigInteger)
    xml_file: Mapped[str] = mapped_column(Text)
    record_id: Mapped[str] = mapped_column(Text)
