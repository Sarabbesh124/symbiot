"""Persistent schema. Evolve with Alembic revisions, not startup DDL."""
from sqlalchemy import JSON, Boolean, Column, ForeignKey, Integer, MetaData, String, Table, Text, UniqueConstraint, Index

metadata = MetaData()
users = Table("users", metadata,
    Column("id", String(36), primary_key=True), Column("issuer", String(255), nullable=False),
    Column("subject", String(255), nullable=False), Column("name", String(255), nullable=False),
    Column("email", String(255)), Column("created_at", Integer, nullable=False),
    UniqueConstraint("issuer", "subject", name="uq_user_identity"))
sessions = Table("sessions", metadata,
    Column("id", String(64), primary_key=True), Column("owner", String(36), ForeignKey("users.id"), nullable=False),
    Column("csrf", String(64), nullable=False), Column("expires_at", Integer, nullable=False, index=True),
    Column("token_cipher", Text, nullable=False))
devices = Table("devices", metadata,
    Column("id", String(64), primary_key=True), Column("owner", String(128), nullable=False, index=True),
    Column("name", String(80), nullable=False), Column("board", String(32), nullable=False),
    Column("lifecycle", String(24), nullable=False), Column("version", Integer, nullable=False),
    Column("created_at", Integer, nullable=False), Column("claimed_at", Integer),
    Column("last_seen", Integer), Column("status", String(16)), Column("status_at", Integer),
    Column("telemetry", JSON), Column("targets", JSON, nullable=False), Column("capabilities", JSON))
device_members = Table("device_members", metadata,
    Column("device_id", String(64), ForeignKey("devices.id"), primary_key=True),
    Column("user_id", String(36), ForeignKey("users.id"), primary_key=True, index=True),
    Column("role", String(16), nullable=False))
credentials = Table("device_credentials", metadata,
    Column("username", String(128), primary_key=True), Column("device_id", String(64), ForeignKey("devices.id"), index=True, nullable=False),
    Column("version", Integer, nullable=False), Column("state", String(24), nullable=False),
    Column("refs", JSON, nullable=False), Column("secret_cipher", Text),
    Column("claim_hash", String(64)), Column("claim_expires", Integer),
    Column("revealed", Boolean, nullable=False, default=False))
commands = Table("commands", metadata,
    Column("id", String(36), primary_key=True), Column("device_id", String(64), ForeignKey("devices.id"), nullable=False, index=True),
    Column("owner", String(128), nullable=False), Column("target", String(64), nullable=False),
    Column("state", JSON, nullable=False), Column("status", String(24), nullable=False),
    Column("created_at", Integer, nullable=False), Column("expires_at", Integer, nullable=False),
    Column("ack_at", Integer), Column("reported_state", JSON))
# Preserve the original event table and its historical data.
events = Table("events", metadata,
    Column("id", Integer, primary_key=True), Column("owner", String(128), nullable=False, index=True),
    Column("device_id", String(64), nullable=False, index=True), Column("kind", String(16), nullable=False),
    Column("received_at", Integer, nullable=False), Column("payload", JSON, nullable=False))

Index("ix_devices_owner_created", devices.c.owner, devices.c.created_at)
Index("ix_commands_device_created", commands.c.device_id, commands.c.created_at)
Index("ix_events_owner_device_id", events.c.owner, events.c.device_id, events.c.id)
