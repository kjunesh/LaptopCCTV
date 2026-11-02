"""Windows service host for Laptop CCTV Server.

The service runs the same FastAPI/uvicorn application as ``backend/run.py`` but
without a console window.  Install, remove and control it with the batch files
in this directory (run them as Administrator) or directly with::

    .venv\\Scripts\\python.exe service\\laptopcctv_service.py --startup auto install
    .venv\\Scripts\\python.exe service\\laptopcctv_service.py start
    .venv\\Scripts\\python.exe service\\laptopcctv_service.py stop
    .venv\\Scripts\\python.exe service\\laptopcctv_service.py remove

The service account is LocalSystem by default.  It starts automatically at
boot, before any user signs in.  Camera and microphone access from Windows
Session 0 depends on the device driver; see docs/SERVICE.md.
"""

from __future__ import annotations

import contextlib
import logging
import os
import sys
import sysconfig
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

SERVICE_NAME = "LaptopCCTV"
SERVICE_DISPLAY_NAME = "Laptop CCTV Server"
SERVICE_DESCRIPTION = (
    "Always-on local CCTV server with live video/audio, motion recording, "
    "web dashboard and remote access."
)

SERVICE_LOG = PROJECT_ROOT / "logs" / "service.log"

_SERVICE_COMMANDS = frozenset(
    {"install", "update", "remove", "start", "stop", "restart", "debug"}
)
_OPTIONS_WITH_VALUE = (
    "--username",
    "--password",
    "--startup",
    "--perfmonini",
    "--perfmondll",
    "--wait",
)
_OPTION_FLAGS = frozenset({"--interactive"})


def _normalize_service_argv(argv: list[str]) -> list[str]:
    """Put pywin32 options before the service command.

    ``win32serviceutil`` uses :func:`getopt.getopt`, which stops parsing at the
    first non-option.  The intuitive form ``install --startup auto`` therefore
    prints the usage text and exits with code 1.  Accept either order and pass
    ``--startup auto install`` to pywin32.
    """

    if not argv:
        return argv
    program, tokens = argv[0], argv[1:]
    options: list[str] = []
    command: Optional[str] = None
    extra: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        value_option = next(
            (
                option
                for option in _OPTIONS_WITH_VALUE
                if token == option or token.startswith(option + "=")
            ),
            None,
        )
        if value_option:
            options.append(token)
            if token == value_option and index + 1 < len(tokens):
                options.append(tokens[index + 1])
                index += 1
        elif token in _OPTION_FLAGS:
            options.append(token)
        elif command is None and token in _SERVICE_COMMANDS:
            command = token
        else:
            extra.append(token)
        index += 1
    if command is None:
        return [program, *options, *extra]
    return [program, *options, command, *extra]


def _service_command(argv: list[str]) -> Optional[str]:
    """Return the service command from an already normalized argument list."""

    tokens = argv[1:]
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in _OPTIONS_WITH_VALUE:
            index += 2
            continue
        if any(token.startswith(option + "=") for option in _OPTIONS_WITH_VALUE):
            index += 1
            continue
        if token in _OPTION_FLAGS:
            index += 1
            continue
        return token if token in _SERVICE_COMMANDS else None
    return None


def _machine_path() -> str:
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "Path")
            return str(value)
    except OSError:
        return os.environ.get("PATH", "")


def _configure_service_environment(service_name: str = SERVICE_NAME) -> list[str]:
    """Give the pywin32 host access to the virtual environment.

    ``pythonservice.exe`` embeds Python and does not process the virtual
    environment's ``.pth`` files, so ``servicemanager`` and the other pywin32
    modules are not importable unless ``PYTHONPATH`` points at their folders.
    The host also needs ``pywintypes312.dll`` and ``python312.dll`` on
    ``PATH``.  Writing the per-service ``Environment`` value here means every
    install path (installer, ``install_service.bat`` or a direct ``install``
    command) configures it the same way.
    """

    import winreg

    site_packages = Path(sysconfig.get_paths()["purelib"]).resolve()
    python_path = os.pathsep.join(
        str(path)
        for path in (
            site_packages,
            site_packages / "win32",
            site_packages / "win32" / "lib",
            site_packages / "pythonwin",
        )
    )
    path_parts = [
        str(site_packages / "pywin32_system32"),
        str(Path(sys.base_prefix).resolve()),
        _machine_path(),
    ]
    service_path = os.pathsep.join(part for part in path_parts if part)
    values = [f"PYTHONPATH={python_path}", f"PATH={service_path}"]
    key_path = rf"SYSTEM\CurrentControlSet\Services\{service_name}"
    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE, key_path, 0, winreg.KEY_SET_VALUE
    ) as key:
        winreg.SetValueEx(key, "Environment", 0, winreg.REG_MULTI_SZ, values)
    LOG.info("Configured service environment for %s", service_name)
    LOG.info("PYTHONPATH=%s", python_path)
    return values


def _build_service_logger() -> logging.Logger:
    """A dedicated log that survives the application's logging setup."""

    logger = logging.getLogger("laptopcctv.windows_service")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if logger.handlers:
        return logger
    try:
        SERVICE_LOG.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            SERVICE_LOG, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)-8s %(name)s [%(threadName)s] %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
        logger.addHandler(handler)
    except OSError:
        # If the install directory is read-only, service errors still go to the
        # Windows event log through servicemanager.
        pass
    return logger


LOG = _build_service_logger()

try:  # pywin32 is only available on Windows.
    import servicemanager
    import win32event
    import win32service
    import win32serviceutil

    WINDOWS_SERVICE_SUPPORT = True
except ImportError:  # pragma: no cover - exercised on non-Windows hosts only
    servicemanager = None  # type: ignore[assignment]
    win32event = None  # type: ignore[assignment]
    win32service = None  # type: ignore[assignment]
    win32serviceutil = None  # type: ignore[assignment]
    WINDOWS_SERVICE_SUPPORT = False


def _config_path() -> Path:
    raw = os.getenv("LAPTOP_CCTV_CONFIG", "").strip()
    if not raw:
        return PROJECT_ROOT / "config" / "config.json"
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / candidate
    return candidate


def _service_event_log(message: str, error: bool = False) -> None:
    LOG.info(message) if not error else LOG.error(message)
    if not WINDOWS_SERVICE_SUPPORT or servicemanager is None:
        return
    try:
        if error:
            servicemanager.LogErrorMsg(message)
        else:
            servicemanager.LogInfoMsg(message)
    except Exception:
        # Event logging can fail while the service is starting/stopping.
        pass


class LaptopCCTVService(win32serviceutil.ServiceFramework if WINDOWS_SERVICE_SUPPORT else object):
    _svc_name_ = SERVICE_NAME
    _svc_display_name_ = SERVICE_DISPLAY_NAME
    _svc_description_ = SERVICE_DESCRIPTION
    _svc_deps_ = ["Tcpip"]

    def __init__(self, args) -> None:  # type: ignore[no-untyped-def]
        if not WINDOWS_SERVICE_SUPPORT:
            raise RuntimeError("The Windows service host requires pywin32")
        super().__init__(args)
        self.hWaitStop = win32event.CreateEvent(None, 0, 0, None)
        self.server = None  # type: ignore[assignment]
        self._stop_lock = threading.Lock()
        self._stop_requested = False

    # --------------------------------------------------------------- lifecycle
    def SvcStop(self) -> None:
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        with self._stop_lock:
            self._stop_requested = True
        if win32event is not None:
            win32event.SetEvent(self.hWaitStop)
        server = self.server
        if server is not None:
            # uvicorn exits its serve loop gracefully after this flag is set.
            server.should_exit = True
        _service_event_log("Stop requested; shutting down the CCTV server")

    def SvcShutdown(self) -> None:
        self.SvcStop()

    def SvcDoRun(self) -> None:
        self.ReportServiceStatus(win32service.SERVICE_RUNNING)
        _service_event_log(f"{SERVICE_DISPLAY_NAME} starting")
        try:
            self._serve()
        except Exception as exc:
            _service_event_log(
                f"{SERVICE_DISPLAY_NAME} failed to run: {type(exc).__name__}: {exc}",
                error=True,
            )
            LOG.exception("Service host failed")
            raise
        finally:
            _service_event_log(f"{SERVICE_DISPLAY_NAME} stopped")

    # ------------------------------------------------------------------ server
    def _serve(self) -> None:
        import asyncio

        import uvicorn

        from app import __app_name__, __version__
        from app.config import load_startup_config
        from app.main import create_app
        from app.utils import setup_logging

        config_path = _config_path()
        startup, paths = load_startup_config(config_path)
        setup_logging(paths, startup.log_level)
        LOG.info("Starting %s %s from %s", __app_name__, __version__, config_path)
        LOG.info("Data directory: %s", paths.data_dir)

        app = create_app(startup, paths)
        # pywin32 runs SvcDoRun on a worker thread.  The Proactor event loop
        # calls signal.set_wakeup_fd(), which only works on the main thread,
        # so use the selector loop in the service and let uvicorn create it
        # through the current policy (loop="none").
        if os.name == "nt":
            try:
                asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
            except AttributeError:  # pragma: no cover - future Python versions
                pass
        config = uvicorn.Config(
            app,
            host=startup.host,
            port=startup.port,
            log_level=startup.log_level.lower(),
            # The service host has no stdout/stderr (sys.stdout is None), and
            # uvicorn's default formatter calls sys.stdout.isatty().  The app's
            # setup_logging() already configures file logging and lets uvicorn
            # loggers propagate to it.
            log_config=None,
            loop="none",
            access_log=False,
            proxy_headers=startup.trust_proxy,
            forwarded_allow_ips="*" if startup.trust_proxy else None,
            server_header=False,
            timeout_keep_alive=30,
            timeout_graceful_shutdown=15,
            limit_concurrency=200,
            backlog=2048,
            ssl_certfile=startup.tls.certfile or None if startup.tls.enabled else None,
            ssl_keyfile=startup.tls.keyfile or None if startup.tls.enabled else None,
        )
        self.server = uvicorn.Server(config)
        # pywin32 may run SvcDoRun on a thread where signal handlers cannot be
        # installed, even though threading.main_thread() reports otherwise.
        # The SCM controls shutdown through SvcStop(), so uvicorn's signal
        # capture is unnecessary and would raise ValueError here.
        self.server.capture_signals = contextlib.nullcontext  # type: ignore[method-assign]
        if self._stop_requested:
            self.server.should_exit = True
        LOG.info(
            "Listening on %s://%s:%s (TLS %s)",
            "https" if startup.tls.enabled else "http",
            startup.host,
            startup.port,
            "on" if startup.tls.enabled else "off",
        )
        try:
            self.server.run()
        finally:
            self.server = None


def _print_usage() -> None:
    print(
        "Laptop CCTV Server Windows service host\n"
        "Usage (run as Administrator):\n"
        "  python service\\laptopcctv_service.py --startup auto install\n"
        "  python service\\laptopcctv_service.py --wait 30 start\n"
        "  python service\\laptopcctv_service.py --wait 30 stop\n"
        "  python service\\laptopcctv_service.py remove\n"
        "  python service\\laptopcctv_service.py debug\n"
    )


def main(argv: Optional[list[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not WINDOWS_SERVICE_SUPPORT:
        print(
            "The Windows service host requires pywin32. "
            "Install it with: .venv\\Scripts\\pip install pywin32",
            file=sys.stderr,
        )
        return 2
    if not args:
        _print_usage()
        return 1
    normalized = _normalize_service_argv([sys.argv[0], *args])
    command = _service_command(normalized)
    try:
        result = win32serviceutil.HandleCommandLine(
            LaptopCCTVService, argv=normalized
        )
    except SystemExit as exc:  # HandleCommandLine uses SystemExit for errors
        return int(exc.code or 0)
    except Exception as exc:
        print(f"Service command failed: {exc}", file=sys.stderr)
        LOG.exception("Service command failed")
        return 1
    exit_code = int(result or 0)
    if exit_code == 0 and command in {"install", "update"}:
        try:
            _configure_service_environment()
        except OSError as exc:
            print(
                f"Service environment setup failed: {exc}\n"
                "Run this command from an elevated prompt.",
                file=sys.stderr,
            )
            LOG.exception("Service environment setup failed")
            return 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
