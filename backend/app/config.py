"""Startup configuration and filesystem layout.

Everything that must be known before the database, camera or web server starts
lives in ``config/config.json``.  All paths are derived from ``data_dir`` so the
application can keep code and data in separate locations (for example
``C:\\Program Files\\LaptopCCTV`` and ``C:\\ProgramData\\LaptopCCTV``).
"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field, field_validator

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "config.json"
_ENV_PREFIX = "LAPTOP_CCTV_"


class ConfigError(RuntimeError):
    """Raised when the startup configuration is unreadable or invalid."""


class TLSConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    enabled: bool = False
    certfile: str = ""
    keyfile: str = ""


class StartupConfig(BaseModel):
    """Configuration that cannot be changed from the web UI."""

    model_config = ConfigDict(extra="ignore")

    host: str = "0.0.0.0"
    port: int = Field(8080, ge=1, le=65535)
    data_dir: str = ""
    database_url: str = ""
    log_level: str = "INFO"
    trust_proxy: bool = False
    public_url: str = ""
    allowed_hosts: list[str] = Field(default_factory=lambda: ["*"])
    tls: TLSConfig = Field(default_factory=TLSConfig)

    @field_validator("log_level")
    @classmethod
    def _log_level(cls, value: str) -> str:
        level = value.upper().strip()
        if level not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("log_level must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
        return level

    @field_validator("host")
    @classmethod
    def _host(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("host must not be empty")
        return value


@dataclass(frozen=True)
class AppPaths:
    """Resolved filesystem locations used by the whole application."""

    root: Path
    data_dir: Path
    config_dir: Path
    database_dir: Path
    recordings_dir: Path
    snapshots_dir: Path
    logs_dir: Path
    temp_dir: Path
    startup_config: Path
    database_url: str
    setup_token_file: Path

    @property
    def database_file(self) -> Optional[Path]:
        prefix = "sqlite:///"
        if not self.database_url.startswith(prefix):
            return None
        raw = self.database_url[len(prefix) :]
        if not raw or raw == ":memory:" or raw.startswith("file::memory:"):
            return None
        return Path(raw)

    def ensure(self) -> None:
        for directory in (
            self.data_dir,
            self.config_dir,
            self.database_dir,
            self.recordings_dir,
            self.snapshots_dir,
            self.logs_dir,
            self.temp_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


def _read_config_file(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"Could not read {path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} must contain a JSON object")
    return raw


def _write_default_config(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    example = {
        "host": "0.0.0.0",
        "port": 8080,
        "data_dir": "",
        "database_url": "",
        "log_level": "INFO",
        "trust_proxy": False,
        "public_url": "",
        "allowed_hosts": ["*"],
        "tls": {"enabled": False, "certfile": "", "keyfile": ""},
    }
    if not path.exists():
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(example, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)


def _env_bool(name: str) -> Optional[bool]:
    raw = os.getenv(name)
    if raw is None:
        return None
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _apply_environment(data: Dict[str, Any]) -> Dict[str, Any]:
    """Environment overrides are useful for tests and service wrappers."""

    mappings: Dict[str, Tuple[str, Any]] = {
        "HOST": ("host", str),
        "PORT": ("port", int),
        "DATA_DIR": ("data_dir", str),
        "DATABASE_URL": ("database_url", str),
        "LOG_LEVEL": ("log_level", str),
        "PUBLIC_URL": ("public_url", str),
        "TRUST_PROXY": ("trust_proxy", bool),
        "TLS_CERT": ("tls.certfile", str),
        "TLS_KEY": ("tls.keyfile", str),
    }
    for env_name, (key, caster) in mappings.items():
        raw = os.getenv(_ENV_PREFIX + env_name)
        if raw is None:
            continue
        if caster is bool:
            value: Any = raw.strip().lower() in {"1", "true", "yes", "on"}
        else:
            try:
                value = caster(raw)
            except ValueError:
                continue
        if key.startswith("tls."):
            data.setdefault("tls", {})[key.split(".", 1)[1]] = value
        else:
            data[key] = value

    tls_enabled = _env_bool(_ENV_PREFIX + "TLS_ENABLED")
    if tls_enabled is not None:
        data.setdefault("tls", {})["enabled"] = tls_enabled

    allowed = os.getenv(_ENV_PREFIX + "ALLOWED_HOSTS")
    if allowed:
        data["allowed_hosts"] = [item.strip() for item in allowed.split(",") if item.strip()]
    return data


def _resolve_data_dir(raw: str, config_path: Path) -> Path:
    if not raw:
        return PROJECT_ROOT
    candidate = Path(os.path.expandvars(os.path.expanduser(raw)))
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / candidate
    return candidate.resolve()


def _build_paths(cfg: StartupConfig, config_path: Path) -> AppPaths:
    data_dir = _resolve_data_dir(cfg.data_dir, config_path)
    database_dir = data_dir / "database"
    database_url = cfg.database_url.strip()
    if not database_url:
        database_url = "sqlite:///" + (database_dir / "laptop_cctv.db").as_posix()
    return AppPaths(
        root=PROJECT_ROOT,
        data_dir=data_dir,
        config_dir=data_dir / "config",
        database_dir=database_dir,
        recordings_dir=data_dir / "recordings",
        snapshots_dir=data_dir / "snapshots",
        logs_dir=data_dir / "logs",
        temp_dir=data_dir / "temp",
        startup_config=config_path,
        database_url=database_url,
        setup_token_file=data_dir / "config" / "setup_token.txt",
    )


def load_startup_config(config_path: Optional[Path] = None) -> Tuple[StartupConfig, AppPaths]:
    """Load config/config.json, apply env overrides, and create directories."""

    path = Path(config_path or os.getenv(_ENV_PREFIX + "CONFIG") or DEFAULT_CONFIG_PATH).expanduser()
    if not path.is_absolute():
        path = (PROJECT_ROOT / path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_default_config(path)

    data = _read_config_file(path)
    data = _apply_environment(data)
    try:
        cfg = StartupConfig.model_validate(data)
    except Exception as exc:  # pydantic.ValidationError and friends
        raise ConfigError(f"Invalid startup configuration in {path}: {exc}") from exc

    paths = _build_paths(cfg, path)
    paths.ensure()

    if cfg.tls.enabled:
        cert = Path(os.path.expandvars(cfg.tls.certfile))
        key = Path(os.path.expandvars(cfg.tls.keyfile))
        if not cert.is_absolute():
            cert = (path.parent / cert).resolve()
        if not key.is_absolute():
            key = (path.parent / key).resolve()
        if not cert.is_file() or not key.is_file():
            raise ConfigError(
                "HTTPS is enabled but the certificate or key file is missing. "
                f"cert={cert} key={key}"
            )
        cfg.tls.certfile = str(cert)
        cfg.tls.keyfile = str(key)

    return cfg, paths


def is_https(cfg: StartupConfig) -> bool:
    return bool(cfg.tls.enabled or cfg.public_url.lower().startswith("https://"))


def local_base_url(cfg: StartupConfig, port: Optional[int] = None) -> str:
    scheme = "https" if cfg.tls.enabled else "http"
    host = "127.0.0.1" if cfg.host in {"0.0.0.0", "::", ""} else cfg.host
    return f"{scheme}://{host}:{port or cfg.port}"


def public_base_url(cfg: StartupConfig) -> str:
    if cfg.public_url:
        return cfg.public_url.rstrip("/")
    return local_base_url(cfg)


def get_or_create_setup_token(paths: AppPaths) -> str:
    token_file = paths.setup_token_file
    token_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        token = token_file.read_text(encoding="utf-8").strip()
        if token:
            return token
    except OSError:
        pass
    token = secrets.token_urlsafe(24)
    token_file.write_text(token + "\n", encoding="utf-8")
    try:
        os.chmod(token_file, 0o600)
    except OSError:
        pass
    return token


def clear_setup_token(paths: AppPaths) -> None:
    try:
        paths.setup_token_file.unlink(missing_ok=True)
    except OSError:
        pass
