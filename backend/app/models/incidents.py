from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Column, ForeignKey, Identity, Index, String, Table, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAt, Timestamps, UUIDPrimaryKey, one_of
from app.models.enums import IncidentStatus, IncidentType, Severity
from app.models.identity import User

service_dependencies = Table(
    "service_dependencies",
    Base.metadata,
    Column("service_id", ForeignKey("services.id", ondelete="CASCADE"), primary_key=True),
    Column("depends_on_id", ForeignKey("services.id", ondelete="CASCADE"), primary_key=True),
    CheckConstraint("service_id <> depends_on_id", name="no_self_dependency"),
)


class Service(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "services"
    name: Mapped[str] = mapped_column(String(100), unique=True)
    kind: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(Text)
    environment: Mapped[str] = mapped_column(String(40), default="production")
    owner_team: Mapped[str] = mapped_column(String(100))
    health_url: Mapped[str | None] = mapped_column(Text)
    dependencies: Mapped[list[Service]] = relationship(
        secondary=service_dependencies,
        primaryjoin=lambda: Service.id == service_dependencies.c.service_id,
        secondaryjoin=lambda: Service.id == service_dependencies.c.depends_on_id,
        lazy="selectin",
        join_depth=1,
    )


class Incident(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "incidents"
    number: Mapped[int] = mapped_column(Identity(start=1001), unique=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), default=IncidentStatus.OPEN)
    severity: Mapped[str | None] = mapped_column(String(20))
    incident_type: Mapped[str | None] = mapped_column(String(40))
    environment: Mapped[str | None] = mapped_column(String(40))
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("services.id", ondelete="SET NULL"), index=True
    )
    reporter_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    source: Mapped[str] = mapped_column(String(40), default="manual")
    external_ref: Mapped[str | None] = mapped_column(String(100))
    resolution: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None]
    service: Mapped[Service | None] = relationship(lazy="joined")
    reporter: Mapped[User] = relationship(lazy="joined")

    __table_args__ = (
        one_of("status", IncidentStatus),
        one_of("severity", Severity),
        one_of("incident_type", IncidentType),
        Index("ix_incidents_status_created_at", "status", "created_at"),
    )

    @property
    def reference(self) -> str:
        return f"INC-{self.number}"


class IncidentComment(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "incident_comments"
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    author_label: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
