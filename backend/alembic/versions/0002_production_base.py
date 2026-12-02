"""Production base: users/roles, SOS idempotency + clustering + dispatch,
audit trail fields, shelter needs, conditional PostGIS geography.

Revision ID: 0002_production_base
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_production_base"
down_revision = "0001"
branch_labels = None
depends_on = None


def _columns(inspector, table):
    try:
        return {c["name"] for c in inspector.get_columns(table)}
    except Exception:
        return set()


def _add_if_missing(table, column):
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if column.name not in _columns(inspector, table):
        op.add_column(table, column)


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    if "users" not in tables:
        op.create_table(
            "users",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("email", sa.String(320), nullable=False),
            sa.Column("name", sa.String(200), nullable=True),
            sa.Column("hashed_password", sa.String(255), nullable=False),
            sa.Column("role", sa.String(20), nullable=False, server_default="CITIZEN"),
            sa.Column("is_active", sa.Boolean, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True)),
        )
        op.create_index("ix_users_email", "users", ["email"], unique=True)

    # SOS integrity / clustering / dispatch
    _add_if_missing("sos_tickets", sa.Column("idempotency_key", sa.String(64), nullable=True))
    _add_if_missing("sos_tickets", sa.Column("parent_incident_id", sa.String(36), nullable=True))
    _add_if_missing("sos_tickets", sa.Column("duplicate_count", sa.Integer, server_default="0"))
    _add_if_missing("sos_tickets", sa.Column("assigned_unit", sa.String(100), nullable=True))
    _add_if_missing("sos_tickets", sa.Column("required_needs", sa.JSON, nullable=True))
    _add_if_missing("sos_tickets", sa.Column("citizen_id", sa.String(36), nullable=True))
    inspector = sa.inspect(bind)
    indexes = {i["name"] for i in inspector.get_indexes("sos_tickets")}
    if "ix_sos_idempotency_key" not in indexes:
        op.create_index("ix_sos_idempotency_key", "sos_tickets", ["idempotency_key"], unique=True)
    if "ix_sos_parent_incident" not in indexes:
        op.create_index("ix_sos_parent_incident", "sos_tickets", ["parent_incident_id"])

    # Audit trail
    _add_if_missing("audit_logs", sa.Column("actor_id", sa.String(36), nullable=True))
    _add_if_missing("audit_logs", sa.Column("previous_status", sa.String(20), nullable=True))
    _add_if_missing("audit_logs", sa.Column("new_status", sa.String(20), nullable=True))
    _add_if_missing("audit_logs", sa.Column("reason", sa.Text, nullable=True))
    _add_if_missing("audit_logs", sa.Column("request_id", sa.String(64), nullable=True))

    # Shelter needs
    _add_if_missing("shelters", sa.Column("needs_supported", sa.JSON, nullable=True))

    # Conditional PostGIS: only on PostgreSQL with the extension available.
    # On SQLite (and non-PostGIS Postgres) this is a clean no-op and the
    # application uses its Haversine fallback.
    if bind.dialect.name == "postgresql":
        has_postgis = bind.execute(sa.text(
            "SELECT 1 FROM pg_available_extensions WHERE name = 'postgis'"
        )).scalar_one_or_none()
        if has_postgis:
            op.execute("CREATE EXTENSION IF NOT EXISTS postgis")
            shelter_cols = _columns(sa.inspect(bind), "shelters")
            if "location" not in shelter_cols:
                op.execute("ALTER TABLE shelters ADD COLUMN location geography(Point, 4326)")
                op.execute("UPDATE shelters SET location = ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography")
                op.execute("CREATE INDEX ix_shelters_location_gist ON shelters USING GIST (location)")
            sos_cols = _columns(sa.inspect(bind), "sos_tickets")
            if "location" not in sos_cols:
                op.execute("ALTER TABLE sos_tickets ADD COLUMN location geography(Point, 4326)")
                op.execute("UPDATE sos_tickets SET location = ST_SetSRID(ST_MakePoint(longitude, latitude), 4326)::geography")
                op.execute("CREATE INDEX ix_sos_location_gist ON sos_tickets USING GIST (location)")


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP INDEX IF EXISTS ix_sos_location_gist")
        op.execute("DROP INDEX IF EXISTS ix_shelters_location_gist")
        op.execute("ALTER TABLE sos_tickets DROP COLUMN IF EXISTS location")
        op.execute("ALTER TABLE shelters DROP COLUMN IF EXISTS location")
    for table, col in [
        ("shelters", "needs_supported"),
        ("audit_logs", "request_id"), ("audit_logs", "reason"),
        ("audit_logs", "new_status"), ("audit_logs", "previous_status"), ("audit_logs", "actor_id"),
        ("sos_tickets", "citizen_id"), ("sos_tickets", "required_needs"),
        ("sos_tickets", "assigned_unit"), ("sos_tickets", "duplicate_count"),
        ("sos_tickets", "parent_incident_id"), ("sos_tickets", "idempotency_key"),
    ]:
        try:
            op.drop_column(table, col)
        except Exception:
            pass
    try:
        op.drop_index("ix_sos_parent_incident", table_name="sos_tickets")
    except Exception:
        pass
    try:
        op.drop_index("ix_sos_idempotency_key", table_name="sos_tickets")
    except Exception:
        pass
    op.drop_table("users")
