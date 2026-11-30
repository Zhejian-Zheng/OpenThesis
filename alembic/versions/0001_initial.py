"""Initial task, evidence and explicit memory schema."""

import sqlalchemy as sa

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "research_tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("mode", sa.String(10), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("tool_calls_used", sa.Integer(), nullable=False),
        sa.Column("model_calls_used", sa.Integer(), nullable=False),
        sa.Column("model_tokens_used", sa.Integer(), nullable=False),
        sa.Column("budget_deadline", sa.Float()),
        sa.Column("lease_owner", sa.String(36)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("report", sa.JSON()),
        sa.Column("usage", sa.JSON(), nullable=False),
        sa.Column("error", sa.Text()),
    )
    op.create_index("ix_research_tasks_status", "research_tasks", ["status"])
    op.create_table(
        "research_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("task_id", sa.String(36), sa.ForeignKey("research_tasks.id"), nullable=False),
        sa.Column("kind", sa.String(40), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_research_events_task_id", "research_events", ["task_id"])
    op.create_table(
        "research_papers",
        sa.Column("task_id", sa.String(36), sa.ForeignKey("research_tasks.id"), primary_key=True),
        sa.Column("paper_id", sa.String(200), primary_key=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("dify_document_id", sa.String(200)),
        sa.Column("dify_batch", sa.String(200)),
        sa.Column("indexing_status", sa.String(40), nullable=False),
    )
    op.create_table(
        "research_evidence",
        sa.Column("task_id", sa.String(36), sa.ForeignKey("research_tasks.id"), primary_key=True),
        sa.Column("evidence_id", sa.String(100), primary_key=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_table(
        "user_memories",
        sa.Column("key", sa.String(100), primary_key=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source", sa.String(40), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    if op.get_bind().dialect.name == "postgresql":
        for table in [
            "research_tasks",
            "research_events",
            "research_papers",
            "research_evidence",
            "user_memories",
        ]:
            op.execute(sa.text(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY'))


def downgrade():
    for table in [
        "user_memories",
        "research_evidence",
        "research_papers",
        "research_events",
        "research_tasks",
    ]:
        op.drop_table(table)
