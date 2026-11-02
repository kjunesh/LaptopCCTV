"""Command-line administration for Laptop CCTV Server.

This tool is intended for installers and local administrators.  It does not
start the web server, camera or recorder.

Commands::

    python backend/manage.py info
    python backend/manage.py setup-token
    python backend/manage.py create-user admin --role admin
    python backend/manage.py reset-password admin
    python backend/manage.py set-json "{\"camera\": {\"source\": \"0\"}}"
    python backend/manage.py cleanup
"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import __app_name__, __version__  # noqa: E402
from app.config import load_startup_config  # noqa: E402
from app.database import Database, audit  # noqa: E402
from app.models import User  # noqa: E402
from app.retention import RetentionService  # noqa: E402
from app.security import SecurityService, hash_password, validate_password_strength  # noqa: E402
from app.settings_store import SettingsStore  # noqa: E402
from app.utils import format_duration, setup_logging, utcnow  # noqa: E402

LOG = logging.getLogger("laptopcctv.manage")


def _services(config_path: Path | None):  # type: ignore[no-untyped-def]
    startup, paths = load_startup_config(config_path)
    setup_logging(paths, startup.log_level)
    db = Database(paths.database_url)
    db.create_schema()
    settings = SettingsStore(db)
    security = SecurityService(db, startup, paths, settings)
    return startup, paths, db, settings, security


def _prompt_password(username: str) -> str:
    password = getpass.getpass("New password: ")
    confirm = getpass.getpass("Confirm password: ")
    if password != confirm:
        raise SystemExit("Passwords do not match")
    try:
        validate_password_strength(password, username)
    except ValueError as exc:
        raise SystemExit(str(exc))
    return password


def command_info(args) -> int:  # type: ignore[no-untyped-def]
    startup, paths, db, settings, security = _services(args.config)
    cfg = settings.get()
    with db.session() as session:
        users = session.query(User).order_by(User.created_at).all()
        user_rows = [(u.username, u.role, u.is_active) for u in users]
    print(f"{__app_name__} {__version__}")
    print(f"Data directory : {paths.data_dir}")
    print(f"Database       : {paths.database_file}")
    print(f"Listening      : {startup.host}:{startup.port} (TLS={'on' if startup.tls.enabled else 'off'})")
    print(f"Camera         : {cfg.camera.source!r} {cfg.camera.width}x{cfg.camera.height} @ {cfg.camera.fps}fps")
    print(f"Audio          : {'enabled' if cfg.audio.enabled else 'disabled'}")
    print(f"Recording      : mode={cfg.recording.mode} retention={cfg.recording.retention_days}d")
    print(f"Users          : {len(user_rows)}")
    for username, role, active in user_rows:
        print(f"  - {username} ({role}{'' if active else ', disabled'})")
    print(f"Setup token    : {paths.setup_token_file}" if not user_rows else "Setup          : complete")
    db.dispose()
    return 0


def command_setup_token(args) -> int:  # type: ignore[no-untyped-def]
    _startup, paths, db, _settings, security = _services(args.config)
    token = security.setup_token()
    print(token)
    print(f"(stored in {paths.setup_token_file})", file=sys.stderr)
    db.dispose()
    return 0


def command_create_user(args) -> int:  # type: ignore[no-untyped-def]
    _startup, _paths, db, _settings, security = _services(args.config)
    password = args.password or _prompt_password(args.username)
    try:
        user = security.create_user(args.username, password, args.role)
    except ValueError as exc:
        db.dispose()
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Created user {user.username!r} with role {user.role!r}")
    db.dispose()
    return 0


def command_reset_password(args) -> int:  # type: ignore[no-untyped-def]
    _startup, _paths, db, _settings, security = _services(args.config)
    with db.session() as session:
        user = session.query(User).filter(User.username == args.username).one_or_none()
        if user is None:
            print(f"Error: user {args.username!r} not found", file=sys.stderr)
            db.dispose()
            return 1
        password = args.password or _prompt_password(user.username)
        try:
            validate_password_strength(password, user.username)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            db.dispose()
            return 1
        user.password_hash = hash_password(password)
        user.password_changed_at = utcnow()
        audit(session, "password.reset.cli", username=user.username, detail="Password reset from the command line")
    security.revoke_user_sessions(user.id)
    print(f"Password updated for {user.username!r}; all sessions were revoked")
    db.dispose()
    return 0


def command_set_json(args) -> int:  # type: ignore[no-untyped-def]
    _startup, _paths, db, settings, _security = _services(args.config)
    try:
        patch = json.loads(args.json)
    except json.JSONDecodeError as exc:
        print(f"Invalid JSON: {exc}", file=sys.stderr)
        db.dispose()
        return 1
    if not isinstance(patch, dict):
        print("JSON must be an object", file=sys.stderr)
        db.dispose()
        return 1
    try:
        settings.update(patch)
    except Exception as exc:
        print(f"Rejected: {exc}", file=sys.stderr)
        db.dispose()
        return 1
    print("Settings updated:")
    print(settings.public_dict()["settings"])
    db.dispose()
    return 0


def command_cleanup(args) -> int:  # type: ignore[no-untyped-def]
    _startup, paths, db, settings, _security = _services(args.config)
    retention = RetentionService(db, paths, settings)
    result = retention.cleanup()
    print(json.dumps(result, indent=2))
    db.dispose()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=f"{__app_name__} administration")
    parser.add_argument("--config", type=Path, default=None, help="Path to config/config.json")
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("info", help="Show installation information").set_defaults(func=command_info)
    sub.add_parser("setup-token", help="Create or print the first-run setup token").set_defaults(
        func=command_setup_token
    )

    create = sub.add_parser("create-user", help="Create a dashboard user")
    create.add_argument("username")
    create.add_argument("--role", choices=["admin", "viewer"], default="admin")
    create.add_argument("--password", default="", help="Password (omit for a secure prompt)")
    create.set_defaults(func=command_create_user)

    reset = sub.add_parser("reset-password", help="Reset a user's password")
    reset.add_argument("username")
    reset.add_argument("--password", default="", help="Password (omit for a secure prompt)")
    reset.set_defaults(func=command_reset_password)

    set_json = sub.add_parser("set-json", help="Patch runtime settings with a JSON object")
    set_json.add_argument("json")
    set_json.set_defaults(func=command_set_json)

    sub.add_parser("cleanup", help="Run recording/event retention now").set_defaults(
        func=command_cleanup
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
