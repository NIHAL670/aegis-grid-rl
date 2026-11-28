"""Runtime settings (environment variables prefixed AEGIS_)."""

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_JWT_SECRET_BYTES = 32   # RFC 7518 §3.2: HS256 key >= hash output size
MIN_EVAL_KEY_BYTES = 16
DEV_JWT_SECRET = "dev-insecure-jwt-secret-change-me"
DEV_KEYS = ("admin:admin:dev-admin-key,"
            "researcher:researcher:dev-researcher-key,"
            "verifier:verifier:dev-verifier-key")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AEGIS_", env_file=None)

    database_url: str = "sqlite:///./aegis.db"
    redis_url: str | None = None
    jwt_secret: str = DEV_JWT_SECRET
    jwt_ttl_minutes: int = 480
    # comma-separated name:role:key triples (keys are compared in constant time)
    api_keys: str = DEV_KEYS
    # secret for HMAC-derived hidden evaluation seeds (unset => hidden eval disabled)
    eval_key: str | None = None
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8080"
    experiment_workers: int = 2
    # (the active-session limit is a runtime setting: PUT /api/v1/system/config)
    # directory with the built frontend (single-container deployments such as
    # Hugging Face Spaces); unset => API only (nginx serves the UI in Compose)
    static_dir: str | None = None

    @field_validator("jwt_secret")
    @classmethod
    def _jwt_secret_strength(cls, v):
        if len(v.encode()) < MIN_JWT_SECRET_BYTES:
            raise ValueError("AEGIS_JWT_SECRET must be at least %d bytes" % MIN_JWT_SECRET_BYTES)
        return v

    @field_validator("eval_key")
    @classmethod
    def _eval_key_strength(cls, v):
        if not v:  # unset or empty string (e.g. Compose default) => hidden eval disabled
            return None
        if len(v.encode()) < MIN_EVAL_KEY_BYTES:
            raise ValueError("AEGIS_EVAL_KEY must be at least %d bytes" % MIN_EVAL_KEY_BYTES)
        return v

    @property
    def insecure_defaults(self):
        return self.jwt_secret == DEV_JWT_SECRET or self.api_keys == DEV_KEYS


@lru_cache
def get_settings():
    return Settings()
