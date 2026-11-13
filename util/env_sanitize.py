from __future__ import annotations

import os


def sanitize_no_proxy_for_httpx() -> None:
    """Remove IPv6 entries from NO_PROXY that crash httpx 0.28.x on macOS.

    macOS 终端环境常见的 ``NO_PROXY=localhost,127.0.0.1,::1,[::1]`` 会让
    gradio 构造 httpx.Client 时抛出 ``InvalidURL: Invalid port ':1]'``，
    在导入阶段直接崩溃。这里在导入任何网络库之前把 IPv6 条目移除
    （localhost / 127.0.0.1 条目已足够覆盖本地回环地址）。
    """

    for key in ("NO_PROXY", "no_proxy"):
        raw = os.environ.get(key)
        if not raw:
            continue
        kept = [
            entry
            for entry in raw.split(",")
            if entry.strip().lower() not in {"::1", "[::1]"}
        ]
        os.environ[key] = ",".join(kept)
