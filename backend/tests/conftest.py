import os
os.environ["DATABASE_URL"]="sqlite+aiosqlite:///./test_resqgrid.db"
os.environ["RATE_LIMIT_ENABLED"]="false"
os.environ["AUTH_REQUIRED"]="false"
import pytest, pytest_asyncio
from httpx import AsyncClient, ASGITransport
from app.main import app
from app.database import init_db, engine, Base
from sqlalchemy import text

@pytest_asyncio.fixture(scope="session", autouse=True)
async def setup_db():
    await init_db()
    yield

@pytest_asyncio.fixture
async def client():
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
