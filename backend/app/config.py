from functools import lru_cache
from pydantic import model_validator
from pydantic_settings import BaseSettings

INSECURE_DEMO_JWT_SECRET = "demo-insecure-jwt-secret-change-me"
DEFAULT_CORS_ORIGINS = "http://localhost:5173"


class Settings(BaseSettings):
    app_name: str = "ResQGrid"
    database_url: str = "sqlite+aiosqlite:///./resqgrid.db"
    redis_url: str = "redis://localhost:6379/0"
    # Comma-separated explicit origins (wildcard '*' is disallowed with credentials).
    cors_origins: str = DEFAULT_CORS_ORIGINS
    rate_limit_enabled: bool = True
    rate_limit_requests: int = 100
    rate_limit_window_s: int = 60
    auth_rate_limit_requests: int = 10
    auth_rate_limit_window_s: int = 60
    command_key: str = ""
    pod_count_override: int = 0
    environment: str = "local"
    # Auth. The default JWT secret is a DEMO placeholder for ENVIRONMENT=local only;
    # set JWT_SECRET to a long random value in any non-local deployment.
    jwt_secret: str = INSECURE_DEMO_JWT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_ttl_min: int = 30
    refresh_token_ttl_days: int = 7
    # Optional absolute ceiling on a rotating session family (0 = pure sliding TTL
    # extended by refresh_token_ttl_days on each rotation).
    session_max_lifetime_days: int = 0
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
        raw = self.cors_origins or ""
        return [o.strip() for o in raw.split(",") if o.strip()]

    @model_validator(mode="after")
    def validate_security(self):
        env = (self.environment or "").strip().lower()
        secret = (self.jwt_secret or "").strip()
        if env != "local" and (not secret or secret == INSECURE_DEMO_JWT_SECRET):
            raise ValueError(
                f"Refusing to start with an insecure or empty JWT_SECRET when ENVIRONMENT={self.environment!r}. "
                "Set JWT_SECRET to a strong non-default secret outside ENVIRONMENT=local."
            )
        origins = self.cors_origin_list
        if not origins:
            raise ValueError(
                "CORS_ORIGINS must specify at least one explicit origin (for example 'http://localhost:5173')."
            )
        if "*" in origins:
            raise ValueError(
                "CORS_ORIGINS cannot contain wildcard '*' when credentialed requests are enabled; "
                "configure explicit comma-separated origins instead."
            )
        if self.session_max_lifetime_days < 0:
            raise ValueError("SESSION_MAX_LIFETIME_DAYS must be >= 0.")
        return self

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
