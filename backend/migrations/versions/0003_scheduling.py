"""Owner-scoped appliance planning data and advisory schedules."""
from alembic import op
import sqlalchemy as sa

revision = "0003_scheduling"
down_revision = "0002_project_capabilities"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("scheduling_settings",
        sa.Column("owner", sa.String(128), primary_key=True),
        sa.Column("power_limit_w", sa.Float(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("tariffs", sa.JSON(), nullable=False),
        sa.Column("solar", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False))
    op.create_table("scheduling_appliances",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner", sa.String(128), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("rated_power_w", sa.Float(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("duration_s", sa.Integer(), nullable=False),
        sa.Column("deadline_ts", sa.BigInteger(), nullable=False),
        sa.Column("interruptible", sa.Boolean(), nullable=False))
    op.create_index("ix_scheduling_appliances_owner", "scheduling_appliances", ["owner"])
    op.create_table("scheduling_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner", sa.String(128), nullable=False),
        sa.Column("appliance_id", sa.String(36), sa.ForeignKey("scheduling_appliances.id"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("rated_power_w", sa.Float(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("duration_s", sa.Integer(), nullable=False),
        sa.Column("earliest_start_ts", sa.BigInteger(), nullable=False),
        sa.Column("deadline_ts", sa.BigInteger(), nullable=False),
        sa.Column("interruptible", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.BigInteger(), nullable=False))
    op.create_index("ix_scheduling_jobs_owner", "scheduling_jobs", ["owner"])
    op.create_table("scheduling_schedules",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("owner", sa.String(128), nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("input_revision", sa.String(64), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("entries", sa.JSON(), nullable=False),
        sa.Column("input_snapshot", sa.JSON(), nullable=False),
        sa.Column("alerts", sa.JSON(), nullable=False))
    op.create_index("ix_scheduling_schedules_owner", "scheduling_schedules", ["owner"])


def downgrade():
    op.drop_table("scheduling_schedules")
    op.drop_table("scheduling_jobs")
    op.drop_table("scheduling_appliances")
    op.drop_table("scheduling_settings")
