"""initial
Revision ID: 0001
Revises:
"""
from alembic import op
import sqlalchemy as sa
revision = "0001"
down_revision = None
branch_labels = None
depends_on = None
def upgrade():
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "sos_tickets" not in tables:
        op.create_table("sos_tickets", sa.Column("id", sa.String(36), primary_key=True), sa.Column("latitude", sa.Float), sa.Column("longitude", sa.Float), sa.Column("category", sa.String(20)), sa.Column("headcount", sa.Integer), sa.Column("severity", sa.String(20)), sa.Column("status", sa.String(20)), sa.Column("contact", sa.String(200), nullable=True), sa.Column("notes", sa.Text, nullable=True), sa.Column("region", sa.String(100)), sa.Column("created_at", sa.DateTime(timezone=True)), sa.Column("updated_at", sa.DateTime(timezone=True)))
    if "shelters" not in tables:
        op.create_table("shelters", sa.Column("id", sa.String(36), primary_key=True), sa.Column("name", sa.String(200)), sa.Column("latitude", sa.Float), sa.Column("longitude", sa.Float), sa.Column("capacity", sa.Integer), sa.Column("occupancy", sa.Integer), sa.Column("resources", sa.JSON), sa.Column("region", sa.String(100)), sa.Column("created_at", sa.DateTime(timezone=True)))
    if "alert_broadcasts" not in tables:
        op.create_table("alert_broadcasts", sa.Column("id", sa.String(36), primary_key=True), sa.Column("title", sa.String(200)), sa.Column("message", sa.Text), sa.Column("category", sa.String(20)), sa.Column("severity", sa.String(20)), sa.Column("region", sa.String(100)), sa.Column("latitude", sa.Float, nullable=True), sa.Column("longitude", sa.Float, nullable=True), sa.Column("radius_km", sa.Float), sa.Column("created_by", sa.String(100)), sa.Column("created_at", sa.DateTime(timezone=True)))
    if "audit_logs" not in tables:
        op.create_table("audit_logs", sa.Column("id", sa.String(36), primary_key=True), sa.Column("actor", sa.String(100)), sa.Column("action", sa.String(100)), sa.Column("entity", sa.String(100)), sa.Column("entity_id", sa.String(36)), sa.Column("detail", sa.Text), sa.Column("created_at", sa.DateTime(timezone=True)))
def downgrade():
    op.drop_table("audit_logs"); op.drop_table("alert_broadcasts"); op.drop_table("shelters"); op.drop_table("sos_tickets")
