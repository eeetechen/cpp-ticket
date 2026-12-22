"""CLI entrypoint: ``xmt`` launches the desktop UI by default."""

from __future__ import annotations

import argparse
import multiprocessing
import sys


def _configure_console_encoding() -> None:
    """Make Unicode output safe on legacy Windows consoles."""

    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(encoding="utf-8", errors="backslashreplace")
        except (OSError, ValueError):
            pass


def _sanitize_environment() -> None:
    from util.env_sanitize import sanitize_no_proxy_for_httpx

    sanitize_no_proxy_for_httpx()


def _configure_logging() -> None:
    from loguru import logger

    from xiaomang.store import CredentialStore

    store = CredentialStore()
    store.ensure_dir()
    log_dir = store.root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    logger.remove()
    logger.add(
        sys.stderr,
        level="INFO",
        colorize=False,
        format="<green>{time:HH:mm:ss}</green> | <level>{level: <7}</level> | {message}",
    )
    logger.add(
        str(log_dir / "app.log"),
        level="INFO",
        rotation="5 MB",
        retention=5,
        encoding="utf-8",
        backtrace=False,
        diagnose=False,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="xmt",
        description="小芒抢票助手：本地 Web 界面 + 抢票执行器",
    )
    sub = parser.add_subparsers(dest="command")
    ui = sub.add_parser("ui", help="启动本地浏览器界面（默认）")
    ui.add_argument(
        "--host",
        "--server-name",
        dest="host",
        default="127.0.0.1",
        help="监听地址（默认 127.0.0.1，仅限本机）",
    )
    ui.add_argument(
        "--port",
        type=int,
        default=17870,
        help="监听端口（默认 17870）",
    )
    ui.add_argument(
        "--no-browser",
        action="store_true",
        help="启动后不自动打开浏览器",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    # Required for PyInstaller on Windows and macOS.  Loguru/Gradio may start
    # helper processes; without this, the frozen executable treats the helper
    # arguments as our CLI arguments and exits with an argparse error.
    multiprocessing.freeze_support()
    _configure_console_encoding()
    _sanitize_environment()

    raw = list(sys.argv[1:] if argv is None else argv)
    if not raw:
        raw = ["ui"]
    elif raw[0] in {"-h", "--help", "-V", "--version"}:
        pass
    elif raw[0].startswith("-"):
        raw = ["ui", *raw]

    from app_version import get_app_version

    if raw[0] in {"-V", "--version"}:
        print(get_app_version())
        return

    parser = _build_parser()
    args = parser.parse_args(raw)
    if args.command in (None, "ui"):
        try:
            _configure_logging()
        except Exception as exc:  # pragma: no cover - logging is best effort
            print(f"日志初始化失败（不影响使用）：{exc}", file=sys.stderr)
        from app_cmd.ticker import ui_cmd

        ui_cmd(
            server_name=args.host,
            server_port=args.port,
            inbrowser=not args.no_browser,
        )


if __name__ == "__main__":
    main()
