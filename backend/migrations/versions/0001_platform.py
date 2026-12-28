"""Baseline platform tables; preserve an existing legacy events table.
Revision ID: 0001_platform
"""
from alembic import op
import sqlalchemy as sa

revision = "0001_platform"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("users", sa.Column("id", sa.String(36), primary_key=True), sa.Column("issuer", sa.String(255), nullable=False), sa.Column("subject", sa.String(255), nullable=False), sa.Column("name", sa.String(255), nullable=False), sa.Column("email", sa.String(255)), sa.Column("created_at", sa.Integer, nullable=False), sa.UniqueConstraint("issuer", "subject", name="uq_user_identity"))
    op.create_table("sessions", sa.Column("id", sa.String(64), primary_key=True), sa.Column("owner", sa.String(36), sa.ForeignKey("users.id"), nullable=False), sa.Column("csrf", sa.String(64), nullable=False), sa.Column("expires_at", sa.Integer, nullable=False), sa.Column("token_cipher", sa.Text, nullable=False))
    op.create_index("ix_sessions_expires_at", "sessions", ["expires_at"])
    op.create_table("devices", sa.Column("id", sa.String(64), primary_key=True), sa.Column("owner", sa.String(128), nullable=False), sa.Column("name", sa.String(80), nullable=False), sa.Column("board", sa.String(32), nullable=False), sa.Column("lifecycle", sa.String(24), nullable=False), sa.Column("version", sa.Integer, nullable=False), sa.Column("created_at", sa.Integer, nullable=False), sa.Column("claimed_at", sa.Integer), sa.Column("last_seen", sa.Integer), sa.Column("status", sa.String(16)), sa.Column("status_at", sa.Integer), sa.Column("telemetry", sa.JSON), sa.Column("targets", sa.JSON, nullable=False))
    op.create_index("ix_devices_owner", "devices", ["owner"])
    op.create_table("device_credentials", sa.Column("username", sa.String(128), primary_key=True), sa.Column("device_id", sa.String(64), sa.ForeignKey("devices.id"), nullable=False), sa.Column("version", sa.Integer, nullable=False), sa.Column("state", sa.String(24), nullable=False), sa.Column("refs", sa.JSON, nullable=False), sa.Column("secret_cipher", sa.Text), sa.Column("claim_hash", sa.String(64)), sa.Column("claim_expires", sa.Integer), sa.Column("revealed", sa.Boolean, nullable=False))
    op.create_index("ix_device_credentials_device_id", "device_credentials", ["device_id"])
    op.create_table("commands", sa.Column("id", sa.String(36), primary_key=True), sa.Column("device_id", sa.String(64), sa.ForeignKey("devices.id"), nullable=False), sa.Column("owner", sa.String(128), nullable=False), sa.Column("target", sa.String(64), nullable=False), sa.Column("state", sa.Integer, nullable=False), sa.Column("status", sa.String(24), nullable=False), sa.Column("created_at", sa.Integer, nullable=False), sa.Column("expires_at", sa.Integer, nullable=False), sa.Column("ack_at", sa.Integer), sa.Column("reported_state", sa.Integer))
    op.create_index("ix_commands_device_id", "commands", ["device_id"])
    if not sa.inspect(op.get_bind()).has_table("events"):
        op.create_table("events", sa.Column("id", sa.Integer, primary_key=True), sa.Column("owner", sa.String(128), nullable=False), sa.Column("device_id", sa.String(64), nullable=False), sa.Column("kind", sa.String(16), nullable=False), sa.Column("received_at", sa.Integer, nullable=False), sa.Column("payload", sa.JSON, nullable=False))
        op.create_index("ix_events_owner", "events", ["owner"])
        op.create_index("ix_events_device_id", "events", ["device_id"])


def downgrade():
    raise RuntimeError("Destructive baseline rollback is disabled; restore a verified backup instead")
