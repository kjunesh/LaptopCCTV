"""Console entry point for Laptop CCTV Server.

Usage::

    .venv\\Scripts\\python.exe backend\\run.py
    .venv\\Scripts\\python.exe backend\\run.py --config config\\config.json --port 8080
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import __app_name__, __version__  # noqa: E402
from app.config import load_startup_config, public_base_url  # noqa: E402
from app.main import create_app  # noqa: E402
from app.utils import setup_logging  # noqa: E402

LOG = logging.getLogger("laptopcctv.run")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=f"{__app_name__} {__version__}")
    parser.add_argument("--config", type=Path, default=None, help="Path to config/config.json")
    parser.add_argument("--host", default=None, help="Override the listening address")
    parser.add_argument("--port", type=int, default=None, help="Override the listening port")
    parser.add_argument(
        "--log-level",
        default=None,
        choices=["debug", "info", "warning", "error", "critical"],
        help="Override the log level",
    )
    parser.add_argument("--no-access-log", action="store_true", help="Disable HTTP access logging")
    parser.add_argument("--print-url", action="store_true", help="Print dashboard URLs and exit")
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        startup, paths = load_startup_config(args.config)
    except Exception as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    updates = {}
    if args.host:
        updates["host"] = args.host
    if args.port:
        updates["port"] = args.port
    if args.log_level:
        updates["log_level"] = args.log_level.upper()
    if updates:
        startup = startup.model_copy(update=updates)

    setup_logging(paths, startup.log_level)
    LOG.info("%s %s", __app_name__, __version__)
    LOG.info("Data directory: %s", paths.data_dir)
    if args.print_url:
        print(f"Local: {public_base_url(startup)}")
        from app.utils import get_lan_ip

        scheme = "https" if startup.tls.enabled else "http"
        print(f"LAN:   {scheme}://{get_lan_ip()}:{startup.port}")
        print(f"Setup token: {paths.setup_token_file}")
        return 0

    try:
        app = create_app(startup, paths)
    except Exception as exc:
        LOG.exception("Could not create the application")
        print(f"Startup error: {exc}", file=sys.stderr)
        return 1

    try:
        import uvicorn

        config = uvicorn.Config(
            app,
            host=startup.host,
            port=startup.port,
            log_level=startup.log_level.lower(),
            # setup_logging() installs the file/console handlers; leaving this
            # enabled would replace them and duplicate uvicorn output.
            log_config=None,
            access_log=not args.no_access_log,
            proxy_headers=startup.trust_proxy,
            forwarded_allow_ips="*" if startup.trust_proxy else None,
            server_header=False,
            timeout_keep_alive=30,
            timeout_graceful_shutdown=20,
            limit_concurrency=200,
            backlog=2048,
            ssl_certfile=startup.tls.certfile or None if startup.tls.enabled else None,
            ssl_keyfile=startup.tls.keyfile or None if startup.tls.enabled else None,
        )
        server = uvicorn.Server(config)
        LOG.info("Dashboard URL: %s", public_base_url(startup))
        server.run()
    except KeyboardInterrupt:
        LOG.info("Interrupted")
        return 0
    except Exception:
        LOG.exception("Server stopped with an error")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
