"""Immutable reading products, pinned topics and explicit follow-up relationships."""

import sqlalchemy as sa

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "workspace_versions",
        sa.Column("task_id", sa.String(36), sa.ForeignKey("research_tasks.id"), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("parent_revision", sa.Integer(), nullable=True),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["task_id", "parent_revision"],
            ["workspace_versions.task_id", "workspace_versions.revision"],
            name="fk_workspace_parent",
        ),
    )
    op.create_table(
        "workspace_heads",
        sa.Column("task_id", sa.String(36), sa.ForeignKey("research_tasks.id"), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.ForeignKeyConstraint(
            ["task_id", "revision"],
            ["workspace_versions.task_id", "workspace_versions.revision"],
            name="fk_workspace_head_version",
            deferrable=True,
            initially="DEFERRED",
        ),
    )
    op.create_table(
        "research_topics",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "research_topic_items",
        sa.Column("topic_id", sa.String(36), sa.ForeignKey("research_topics.id"), primary_key=True),
        sa.Column("task_id", sa.String(36), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["task_id", "revision"],
            ["workspace_versions.task_id", "workspace_versions.revision"],
            name="fk_topic_workspace_version",
        ),
    )
    op.create_table(
        "research_followups",
        sa.Column(
            "child_task_id", sa.String(36), sa.ForeignKey("research_tasks.id"), primary_key=True
        ),
        sa.Column("parent_task_id", sa.String(36), nullable=False),
        sa.Column("parent_revision", sa.Integer(), nullable=False),
        sa.Column("parent_hash", sa.String(64), nullable=False),
        sa.Column("claim_id", sa.String(40), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("allow_new_sources", sa.Boolean(), nullable=False),
        sa.Column("evidence_mapping", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["parent_task_id", "parent_revision"],
            ["workspace_versions.task_id", "workspace_versions.revision"],
            name="fk_followup_parent",
        ),
    )
    if op.get_bind().dialect.name == "postgresql":
        for table in (
            "workspace_versions",
            "workspace_heads",
            "research_topics",
            "research_topic_items",
            "research_followups",
        ):
            op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))


def downgrade() -> None:
    for table in (
        "research_followups",
        "research_topic_items",
        "research_topics",
        "workspace_heads",
        "workspace_versions",
    ):
        op.drop_table(table)
