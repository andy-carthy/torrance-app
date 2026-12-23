from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_debug: bool = True
    cors_origins: str = "http://localhost:5173,http://localhost:3000"

    # Database — application runtime uses a non-superuser role so PostgreSQL RLS is enforced.
    database_url: str = (
        "postgresql+asyncpg://torrance_app:torrance_dev_password@localhost:5432/torrance"
    )
    # Admin/migration URL used by Alembic DDL (creates schemas, RLS policies, and triggers).
    database_admin_url: str = (
        "postgresql+asyncpg://postgres:postgres_dev_password@localhost:5432/torrance"
    )

    # Auth (MVP local Argon2 + JWT behind AuthProvider seam)
    auth_jwt_secret: str = "dev-only-secret-change-in-production-32-bytes"
    auth_jwt_algorithm: str = "HS256"
    auth_jwt_expire_minutes: int = 480

    # S3-compatible object storage (RustFS locally, R2/B2/S3/GCS in production)
    storage_backend: str = "s3"  # "s3" | "memory"
    s3_endpoint_url: str | None = "http://localhost:9000"
    s3_region: str = "us-east-1"
    s3_access_key_id: str = "torrance_s3_key"
    s3_secret_access_key: str = "torrance_s3_secret"
    s3_bucket: str = "torrance-artifacts"

    # SEC EDGAR (SEC requires a descriptive User-Agent with contact email)
    sec_edgar_user_agent: str = "TorrancePlatform/0.1 (andycarthy@gmail.com)"

    # Seed admin user (override SEED_ADMIN_PASSWORD in .env for custom local password)
    seed_admin_email: str = "andycarthy@gmail.com"
    seed_admin_name: str = "Andy Carthy"
    seed_admin_password: str = "Torrance2026!"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
