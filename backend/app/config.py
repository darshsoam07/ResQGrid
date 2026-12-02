from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    app_name: str = "ResQGrid"
    database_url: str = "sqlite+aiosqlite:///./resqgrid.db"
    redis_url: str = "redis://localhost:6379/0"
    # Comma-separated origins, or "*" for permissive local development only.
    cors_origins: str = "*"
    rate_limit_enabled: bool = True
    rate_limit_requests: int = 100
    rate_limit_window_s: int = 60
    command_key: str = ""
    pod_count_override: int = 0
    environment: str = "local"
    # Auth. The default JWT secret is a DEMO value for local development only;
    # set JWT_SECRET to a long random value in any real deployment.
    jwt_secret: str = "demo-insecure-jwt-secret-change-me"
    jwt_algorithm: str = "HS256"
    access_token_ttl_min: int = 30
    refresh_token_ttl_days: int = 7
    # When true (fail-closed default), responder/admin endpoints require a valid
    # JWT (401 without one, 403 for the CITIZEN role). Set AUTH_REQUIRED=false
    # only for unauthenticated local development or legacy tests, and note that
    # any supplied Bearer token is still always verified and role-checked.
    auth_required: bool = True
    demo_responder_password: str = "responder-demo-123"
    demo_admin_password: str = "admin-demo-123"
    model_config = {"env_file": ".env", "extra": "ignore"}

    @property
    def cors_origin_list(self) -> list[str]:
        raw = (self.cors_origins or "*").strip()
        if raw == "*":
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]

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
