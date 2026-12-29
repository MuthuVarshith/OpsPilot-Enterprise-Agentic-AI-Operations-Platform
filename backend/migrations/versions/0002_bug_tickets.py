"""bug tickets

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "code_projects",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("repository", sa.String(length=200), nullable=True),
        sa.Column("branch", sa.String(length=200), nullable=False),
        sa.Column("subdirectory", sa.String(length=300), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "source <> 'github' OR repository IS NOT NULL",
            name=op.f("ck_code_projects_github_has_repository"),
        ),
        sa.CheckConstraint("source IN ('sample', 'github')", name=op.f("ck_code_projects_source_valid")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_code_projects")),
        sa.UniqueConstraint("name", name=op.f("uq_code_projects_name")),
    )
    op.add_column(
        "incidents",
        sa.Column("kind", sa.String(length=20), server_default=sa.text("'incident'"), nullable=False),
    )
    op.add_column("incidents", sa.Column("project_id", sa.Uuid(), nullable=True))
    op.add_column("incidents", sa.Column("bug", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.create_index(op.f("ix_incidents_project_id"), "incidents", ["project_id"], unique=False)
    op.create_foreign_key(
        op.f("fk_incidents_project_id_code_projects"),
        "incidents",
        "code_projects",
        ["project_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_check_constraint(op.f("ck_incidents_kind_valid"), "incidents", "kind IN ('incident', 'bug')")
    op.create_check_constraint(
        op.f("ck_incidents_bug_has_project"), "incidents", "kind <> 'bug' OR project_id IS NOT NULL"
    )
    op.add_column(
        "workflows", sa.Column("bug_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("workflows", "bug_result")
    op.drop_constraint(op.f("fk_incidents_project_id_code_projects"), "incidents", type_="foreignkey")
    op.drop_index(op.f("ix_incidents_project_id"), table_name="incidents")
    op.drop_column("incidents", "bug")
    op.drop_column("incidents", "project_id")
    op.drop_column("incidents", "kind")
    op.drop_table("code_projects")
