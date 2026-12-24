"""Reference data. Roles and permissions always. Users, services and documents only in demo mode."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import select

from app.core.config import Settings
from app.core.errors import AppError
from app.database.session import Database
from app.models import Permission, Role, Service, User
from app.models.enums import DocumentCategory, RoleName
from app.observability.logging import get_logger
from app.rag.service import KnowledgeService
from app.security.permissions import PERMISSIONS, ROLES
from app.security.tokens import hash_password

log = get_logger(__name__)
KNOWLEDGE_DIR = Path(__file__).resolve().parents[2] / "seed" / "knowledge"
DEFAULT_DEMO_PASSWORD = "opspilot-demo"  # noqa: S105

USERS = [
    ("admin@opspilot.example", "Asha Admin", RoleName.ADMIN),
    ("operator@opspilot.example", "Omar Operator", RoleName.OPERATOR),
    ("approver@opspilot.example", "Ana Approver", RoleName.OPERATOR),
    ("viewer@opspilot.example", "Vik Viewer", RoleName.VIEWER),
]
SERVICES = {
    "orders-db": ("database", "PostgreSQL primary for orders", "data-platform", []),
    "identity-provider": ("external", "Third-party OpenID Connect provider", "identity", []),
    "search-index": ("datastore", "Search index used by the catalogue", "data-platform", []),
    "auth-service": (
        "api",
        "Validates access tokens issued by the identity provider",
        "identity",
        ["identity-provider"],
    ),
    "orders-api": ("api", "Order creation and lookup API", "commerce", ["orders-db", "auth-service"]),
    "catalog-api": ("api", "Product search and catalogue pages", "commerce", ["search-index"]),
}


async def seed_roles(db: Database) -> None:
    async with db.session() as s:
        permissions = {p.code: p for p in await s.scalars(select(Permission))}
        for code, description in PERMISSIONS.items():
            row = permissions.setdefault(code, Permission(code=code))
            row.description = description
            s.add(row)
        roles = {r.name: r for r in await s.scalars(select(Role))}
        for name, (description, codes) in ROLES.items():
            role = roles.get(name) or Role(name=name)
            role.description = description
            role.permissions = [permissions[c] for c in sorted(codes)]
            s.add(role)


async def seed_first_admin(db: Database, settings: Settings) -> None:
    """Outside demo mode, the first account comes from ADMIN_EMAIL and SEED_PASSWORD. It is never changed later."""
    async with db.session() as s:
        if await s.scalar(select(User.id).limit(1)) is not None:
            return
        if not settings.admin_email or not settings.seed_password:
            log.warning(
                "no_accounts", reason="Set ADMIN_EMAIL and SEED_PASSWORD to create the first administrator"
            )
            return
        role = await s.scalar(select(Role.id).where(Role.name == RoleName.ADMIN))
        hashed = await hash_password(settings.seed_password.get_secret_value())
        s.add(User(email=settings.admin_email, full_name="Administrator", role_id=role, password_hash=hashed))


async def seed_demo(db: Database, settings: Settings) -> None:
    configured = settings.seed_password.get_secret_value() if settings.seed_password else None
    async with db.session() as s:
        if configured is None and settings.environment == "production":
            log.warning("demo_users_not_created", reason="Set SEED_PASSWORD to create them in production")
        elif await s.scalar(select(User.id).limit(1)) is None:
            roles = {r.name: r.id for r in await s.scalars(select(Role))}
            hashed = await hash_password(configured or DEFAULT_DEMO_PASSWORD)
            s.add_all(User(email=e, full_name=n, role_id=roles[r], password_hash=hashed) for e, n, r in USERS)
        existing = {x.name: x for x in await s.scalars(select(Service))}
        for name, (kind, description, team, needs) in SERVICES.items():
            if name not in existing:
                existing[name] = Service(
                    name=name,
                    kind=kind,
                    description=description,
                    owner_team=team,
                    dependencies=[existing[n] for n in needs],
                )
                s.add(existing[name])


async def seed_knowledge(knowledge: KnowledgeService) -> int:
    """File names start with their category, as in `runbook__deployment-rollback.md`."""
    added = 0
    for path in sorted(KNOWLEDGE_DIR.iterdir()):
        category, _, filename = path.name.partition("__")
        if not filename:
            continue
        try:
            await knowledge.ingest(
                filename=filename, data=path.read_bytes(), category=DocumentCategory(category), source="seed"
            )
            added += 1
        except AppError as exc:
            if exc.code != "duplicate_document":
                log.warning("seed_document_failed", filename=filename, error=exc.message)
    return added
