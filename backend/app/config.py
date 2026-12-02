from pydantic_settings import BaseSettings
from functools import lru_cache

class Settings(BaseSettings):
    app_name: str = "ResQGrid"
    database_url: str = "sqlite+aiosqlite:///./resqgrid.db"
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: str = "*"
    rate_limit_enabled: bool = True
    rate_limit_requests: int = 100
    rate_limit_window_s: int = 60
    command_key: str = ""
    pod_count_override: int = 0
    environment: str = "local"
    model_config = {"env_file": ".env", "extra": "ignore"}

    @property
    def normalized_db_url(self) -> str:
        u = self.database_url
        if u.startswith("postgres://"):
            u = "postgresql+asyncpg://" + u[len("postgres://"):]
        elif u.startswith("postgresql://"):
            u = "postgresql+asyncpg://" + u[len("postgresql://"):]
        return u

@lru_cache
def get_settings():
    return Settings()
