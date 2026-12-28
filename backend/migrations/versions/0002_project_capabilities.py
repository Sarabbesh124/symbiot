"""Project-defined capabilities, typed commands and shared access."""
from alembic import op
import sqlalchemy as sa

revision = "0002_project_capabilities"
down_revision = "0001_platform"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("devices", sa.Column("capabilities", sa.JSON))
    op.create_table("device_members",
        sa.Column("device_id", sa.String(64), sa.ForeignKey("devices.id"), primary_key=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("role", sa.String(16), nullable=False))
    op.create_index("ix_device_members_user_id", "device_members", ["user_id"])
    with op.batch_alter_table("commands") as batch:
        batch.alter_column("state", existing_type=sa.Integer(), type_=sa.JSON(), existing_nullable=False, postgresql_using="state::text::json")
        batch.alter_column("reported_state", existing_type=sa.Integer(), type_=sa.JSON(), postgresql_using="reported_state::text::json")
    # Existing hardcoded targets are not a declaration from actual hardware.
    op.execute(sa.text("UPDATE devices SET targets = '[]'"))
    op.create_index("ix_devices_owner_created", "devices", ["owner", "created_at"])
    op.create_index("ix_commands_device_created", "commands", ["device_id", "created_at"])
    op.create_index("ix_events_owner_device_id", "events", ["owner", "device_id", "id"])


def downgrade():
    raise RuntimeError("Typed project commands cannot safely be reduced to binary commands")
