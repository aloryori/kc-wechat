"""发现并连接本机运行中的 Kimi Code 服务（桌面端或 kimi web）。

遵循 KAP 运行时指南：读 server.token，按“桌面端优先、started_at 新到旧”
遍历 server/instances/*.json，逐个探测 /api/v1/kap.md。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx


def kimi_home() -> Path:
    env = os.environ.get("KIMI_CODE_HOME")
    return Path(env) if env else Path.home() / ".kimi-code"


def load_server_token() -> str | None:
    try:
        token = (kimi_home() / "server.token").read_text(encoding="utf-8").strip()
        return token or None
    except OSError:
        return None


def iter_candidates() -> list[str]:
    d = kimi_home() / "server" / "instances"
    items: list[dict] = []
    if d.is_dir():
        for f in d.glob("*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            if data.get("port"):
                items.append(data)
    items.sort(
        key=lambda it: (
            0 if it.get("product") == "kimi-code-desktop" else 1,
            -(it.get("started_at") or 0),
        )
    )
    urls = []
    for it in items:
        host = it.get("host") or "127.0.0.1"
        if host == "0.0.0.0":
            host = "127.0.0.1"
        elif host == "::":
            host = "[::1]"
        urls.append(f"http://{host}:{it['port']}")
    return urls


async def discover_server(http: httpx.AsyncClient, log=print) -> tuple[str, str] | None:
    """返回 (base_url, token)；找不到可用服务时返回 None。"""
    token = load_server_token()
    if not token:
        log("未找到 Kimi Code 服务凭证（server.token）")
        return None
    for base in iter_candidates():
        try:
            r = await http.get(
                f"{base}/api/v1/kap.md",
                headers={"Authorization": f"Bearer {token}"},
                timeout=3,
            )
            if r.status_code == 200:
                log(f"已连接 Kimi Code 服务：{base}")
                return base, token
        except httpx.HTTPError:
            continue
    return None
