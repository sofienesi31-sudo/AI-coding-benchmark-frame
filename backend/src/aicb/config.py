"""Application settings, read from ``AICB_*`` environment variables or a ``.env`` file."""

from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parents[2]
HARNESS_DIR = PACKAGE_DIR / "sandbox" / "harness"

ExecutionMode = Literal["docker", "safe", "unsafe-local"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AICB_", env_file=".env", extra="ignore")

    env: Literal["development", "test", "production"] = "development"
    database_url: str = "sqlite:///./aicb.db"
    dataset_dir: Path = REPO_ROOT / "dataset"

    # --- Execution -------------------------------------------------------------------
    execution_mode: ExecutionMode = "docker"
    sandbox_image: str = "aicb-sandbox:latest"
    sandbox_runtime: str | None = Field(default=None, description="Optional OCI runtime, e.g. 'runsc' for gVisor.")
    sandbox_memory_mb: int = Field(default=512, ge=64, le=8192)
    sandbox_test_memory_mb: int = Field(default=256, ge=32, le=8192)
    sandbox_cpus: float = Field(default=1.0, gt=0, le=16)
    sandbox_pids_limit: int = Field(default=64, ge=8, le=1024)
    sandbox_tmpfs_mb: int = Field(default=64, ge=8, le=1024)
    sandbox_max_wall_s: float = Field(default=600.0, gt=0)
    docker_binary: str = "docker"

    # --- Analysis ----------------------------------------------------------------------
    static_analysis_tools: list[str] = ["ruff", "mypy", "radon", "bandit"]
    static_analysis_timeout_s: float = 60.0

    # --- API / auth --------------------------------------------------------------------
    jwt_secret: SecretStr | None = None
    jwt_expiry_minutes: int = 480
    bootstrap_admin_email: str | None = None
    bootstrap_admin_password: SecretStr | None = None
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    blinding_salt: SecretStr | None = Field(
        default=None, description="Secret for blind-label shuffles; defaults to a value derived from the JWT secret."
    )
    max_candidate_code_bytes: int = Field(default=100_000, ge=1_000, le=1_000_000)
    login_max_failures: int = Field(default=10, ge=1)
    embedded_worker: bool = False
    worker_poll_interval_s: float = 2.0

    @model_validator(mode="after")
    def _check_production(self) -> Settings:
        if self.env == "production":
            if self.execution_mode == "unsafe-local":
                raise ValueError("execution_mode 'unsafe-local' is refused when AICB_ENV=production")
            if self.jwt_secret is None or len(self.jwt_secret.get_secret_value()) < 32:
                raise ValueError("AICB_JWT_SECRET must be set (>= 32 chars) in production")
            if "*" in self.cors_origins:
                raise ValueError("wildcard CORS origins are refused in production")
        return self

    def effective_blinding_salt(self) -> str:
        if self.blinding_salt is not None:
            return self.blinding_salt.get_secret_value()
        return "blinding:" + self.effective_jwt_secret()

    def effective_jwt_secret(self) -> str:
        if self.jwt_secret is not None:
            return self.jwt_secret.get_secret_value()
        return _ephemeral_secret()


@lru_cache(maxsize=1)
def _ephemeral_secret() -> str:
    # Development only: tokens stop working when the process restarts.
    return secrets.token_urlsafe(48)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
