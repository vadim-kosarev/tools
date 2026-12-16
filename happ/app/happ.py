"""VLESS proxy that picks a working link from subscriptions.

Commands:
  run    keep a proxy and the dashboard running
  check  ping and traffic test all links once, then exit
"""

import argparse
import sys

from rich_argparse import RawDescriptionRichHelpFormatter

from settings import add_setting_flags


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="happ.py", description=__doc__, formatter_class=RawDescriptionRichHelpFormatter)
    parser.add_argument("--debug", action="store_true", help="DEBUG log level")
    parser.add_argument("--env", default=None, help="path to the .env file")
    add_setting_flags(parser)
    parser.add_argument("command", nargs="?", choices=["run", "check", "help"])
    return parser


if __name__ == "__main__":
    _parser = _build_parser()
    _args = _parser.parse_args()
    if _args.command in (None, "help"):
        _parser.print_help()
        sys.exit(0)

import asyncio
import logging
import os
import signal
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from dotenv import load_dotenv

from dashboard import start_dashboard
from settings import Settings, load_settings
from state import AppState
from supervisor import Supervisor

logger = logging.getLogger("happ")

ROOT = Path(__file__).resolve().parent


class UptimeFilter(logging.Filter):
    def __init__(self) -> None:
        super().__init__()
        self._started = time.time()

    def filter(self, record: logging.LogRecord) -> bool:
        elapsed = max(record.created - self._started, 0.0)
        hours, rest = divmod(elapsed, 3600)
        minutes, seconds = divmod(rest, 60)
        record.uptime = f"+{int(hours):02d}:{int(minutes):02d}:{seconds:06.3f}"
        return True


def setup_logging(debug: bool) -> None:
    level = "DEBUG" if debug else os.getenv("LOG_LEVEL", "INFO").upper()
    log_dir = ROOT / "logs"
    log_dir.mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.StreamHandler(),
        RotatingFileHandler(log_dir / f"{Path(__file__).stem}.log", maxBytes=5 * 1024 * 1024,
                            backupCount=7, encoding="utf-8"),
    ]
    formatter = logging.Formatter("%(asctime)s %(uptime)s %(levelname)s %(name)s: %(message)s")
    uptime = UptimeFilter()
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(uptime)
    logging.basicConfig(level=getattr(logging, level, logging.INFO), handlers=handlers)


async def run(settings: Settings) -> None:
    state = AppState(settings.public_proxy)
    supervisor = Supervisor(settings, state)
    dashboard = await start_dashboard(state, settings.dashboard_port,
                                      supervisor.request, supervisor.check)
    task = asyncio.create_task(supervisor.run())
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, task.cancel)
    try:
        await task
    except asyncio.CancelledError:
        logger.info("stopping")
    finally:
        await supervisor.stop_checks()
        await dashboard.cleanup()


async def check(settings: Settings) -> None:
    state = AppState(settings.public_proxy)
    await Supervisor(settings, state).check_all()
    for link in state.links.values():
        logger.info("%-10s ping=%s ms traffic=%s speed=%s Mbit/s %s %s %s", link.status,
                    link.ping_ms, link.traffic_ok, link.speed_mbps, link.transport,
                    link.name, link.error)


if __name__ == "__main__":
    load_dotenv(_args.env or ROOT / ".env", override=False)
    setup_logging(_args.debug)
    _settings = load_settings(_args)
    asyncio.run(run(_settings) if _args.command == "run" else check(_settings))
