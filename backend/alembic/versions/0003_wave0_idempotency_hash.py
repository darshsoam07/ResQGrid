"""Wave 0 security hardening: idempotency_hash column on sos_tickets.

Revision ID: 0003_wave0_idempotency_hash
Revises: 0002_production_base
"""
from alembic import op
import sqlalchemy as sa

from app.services import compute_sos_payload_hash

revision = "0003_wave0_idempotency_hash"
down_revision = "0002_production_base"
branch_labels = None
depends_on = None


def _columns(inspector, table):
    try:
        return {c["name"] for c in inspector.get_columns(table)}
    except Exception:
        return set()


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "idempotency_hash" not in _columns(inspector, "sos_tickets"):
        op.add_column("sos_tickets", sa.Column("idempotency_hash", sa.String(64), nullable=True))

    rows = bind.execute(
        sa.text(
            "SELECT id, latitude, longitude, category, headcount, contact, notes, region, required_needs "
            "FROM sos_tickets WHERE idempotency_key IS NOT NULL AND idempotency_hash IS NULL"
        )
    ).mappings().all()
    for r in rows:
        needs = r["required_needs"]
        if isinstance(needs, str):
            import json
            try:
                needs = json.loads(needs)
            except Exception:
                needs = []
        digest = compute_sos_payload_hash(
            latitude=r["latitude"],
            longitude=r["longitude"],
            category=r["category"],
            headcount=r["headcount"],
            contact=r["contact"],
            notes=r["notes"],
            region=r["region"],
            required_needs=needs,
        )
        bind.execute(
            sa.text("UPDATE sos_tickets SET idempotency_hash = :h WHERE id = :id"),
            {"h": digest, "id": r["id"]},
        )


def downgrade():
    try:
        op.drop_column("sos_tickets", "idempotency_hash")
    except Exception:
        pass
