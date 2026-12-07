from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase
from .config import get_settings

settings = get_settings()
_db_url = settings.normalized_db_url
_engine_kwargs = {"echo": False, "future": True}
if _db_url.startswith("sqlite"):
    _engine_kwargs["connect_args"] = {"timeout": 30}
engine = create_async_engine(_db_url, **_engine_kwargs)
AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

class Base(DeclarativeBase):
    pass

async def get_db():
    async with AsyncSessionLocal() as session:
        yield session

def _ensure_wave0_columns(sync_conn):
    """Defensive add-if-missing guard for un-migrated local DBs (mirrors 0002 pattern)."""
    inspector = inspect(sync_conn)
    if "sos_tickets" in inspector.get_table_names():
        cols = {c["name"] for c in inspector.get_columns("sos_tickets")}
        if "idempotency_hash" not in cols:
            sync_conn.execute(text("ALTER TABLE sos_tickets ADD COLUMN idempotency_hash VARCHAR(64)"))

async def init_db():
    from . import models  # noqa
    async with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            await conn.execute(text("SELECT pg_advisory_xact_lock(7277001)"))
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_wave0_columns)
