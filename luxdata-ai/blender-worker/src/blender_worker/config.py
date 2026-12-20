from __future__ import annotations

import os
import secrets
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Where a stock Windows install puts Blender. Set BW_BLENDER_EXE to your own build or
# version; startup says so when this file does not exist.
DEFAULT_BLENDER_EXE = r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="BW_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    blender_exe: Path = Path(DEFAULT_BLENDER_EXE)
    data_dir: Path = Path("./data")

    host: str = "127.0.0.1"
    port: int = 8777

    concurrency: int = 2
    default_timeout_sec: int = 900

    token: str = ""
    auth_disabled: bool = False

    allowed_roots: list[Path] = []
    factory_startup: bool = True

    # How much of a job log the non-streaming endpoint returns.
    log_tail_bytes: int = 256_000

    @field_validator("allowed_roots", mode="before")
    @classmethod
    def _split_roots(cls, v: object) -> object:
        """Accept 'C:\\a;D:\\b' as well as a JSON list, so plain env vars work."""
        if isinstance(v, str):
            v = v.strip()
            if not v or v.startswith("["):
                return [] if not v else v
            return [p for p in (s.strip() for s in v.replace(os.pathsep, ";").split(";")) if p]
        return v

    @field_validator("concurrency")
    @classmethod
    def _positive(cls, v: int) -> int:
        if v < 1:
            raise ValueError("concurrency must be >= 1")
        return v

    # --- derived locations -------------------------------------------------

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "worker.db"

    def resolve(self) -> "Settings":
        """Make paths absolute and ensure directories exist."""
        self.data_dir = self.data_dir.expanduser().resolve()
        self.blender_exe = self.blender_exe.expanduser()
        self.allowed_roots = [p.expanduser().resolve() for p in self.allowed_roots]
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        if not self.token and not self.auth_disabled:
            self.token = secrets.token_urlsafe(32)
            self._token_generated = True
        return self

    @property
    def token_was_generated(self) -> bool:
        return getattr(self, "_token_generated", False)

    def job_dir(self, job_id: str) -> Path:
        return self.jobs_dir / job_id

    def path_allowed(self, path: Path) -> bool:
        """True if `path` is inside the allow-list (or the list is empty)."""
        if not self.allowed_roots:
            return True
        try:
            target = path.expanduser().resolve()
        except OSError:
            return False
        # The worker's own data dir is always reachable, otherwise jobs could not
        # write their artifacts.
        for root in [*self.allowed_roots, self.data_dir]:
            try:
                target.relative_to(root)
                return True
            except ValueError:
                continue
        return False


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings().resolve()
    return _settings


def set_settings(s: Settings) -> None:
    """Used by tests to install a throwaway configuration."""
    global _settings
    _settings = s
