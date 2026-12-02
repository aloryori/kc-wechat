"""kc-wechat 命令行入口。"""
from __future__ import annotations

import argparse
import asyncio
import sys

import httpx

from . import __version__
from .bridge import Bridge
from .config import (
    DEFAULT_BASE_URL,
    config_path,
    ensure_home,
    load_config,
    log,
    save_config,
    sync_buf_path,
    token_path,
)
from .kimi.client import KimiClient
from .kimi.discovery import discover_server
from .weixin.auth import load_token, login


async def amain(force_login: bool, channel_name: str | None) -> int:
    ensure_home()
    cfg = load_config()
    name = channel_name or cfg.get("channel", "wechat")
    async with httpx.AsyncClient() as http:
        if name == "qq":
            from .channels.qq import QQChannel

            qq = cfg.get("qq") or {}
            if not qq.get("appid") or not qq.get("secret"):
                log("未配置 QQ 机器人凭据。")
                log(f"请在 QQ 开放平台（https://q.qq.com）创建机器人，"
                    f"然后把 AppID / AppSecret 填入：{config_path()} 的 qq 字段")
                return 1
            channel = QQChannel(appid=qq["appid"], secret=qq["secret"])
        else:
            from .channels.wechat import WechatChannel

            token = None if force_login else load_token()
            if token:
                log(f"已加载微信机器人凭证（Bot ID: {token.get('accountId')}）")
            else:
                token = await login(http, DEFAULT_BASE_URL, log)
            channel = WechatChannel(http=http, token=token)

        discovered = await discover_server(http, log)
        if not discovered:
            log("未发现运行中的 Kimi Code 服务。")
            log("请先打开 Kimi Code 桌面端（或运行 `kimi web`），然后重新启动本程序。")
            return 1
        base, kimi_token = discovered

        bridge = Bridge(
            http=http,
            channel=channel,
            kimi=KimiClient(http, base, kimi_token),
            cfg=cfg,
            save_cfg=lambda: save_config(cfg),
        )
        await bridge.run()
    return 0


def main() -> None:
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
            except Exception:  # noqa: BLE001
                pass

    parser = argparse.ArgumentParser(
        prog="kc-wechat", description="QQ / 微信远程遥控 Kimi Code"
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--channel",
        choices=["wechat", "qq"],
        default=None,
        help="消息通道（默认读 config.json 的 channel 字段）",
    )
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("run", help="启动桥接服务（默认）")
    sub.add_parser("login", help="重新扫码绑定微信机器人")
    sub.add_parser("logout", help="解除绑定（删除本地凭证）")
    args = parser.parse_args()
    cmd = args.cmd or "run"

    if cmd == "logout":
        for p in (token_path(), sync_buf_path()):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        print("已解除绑定。下次运行 kc-wechat 将重新扫码。")
        return

    try:
        code = asyncio.run(amain(force_login=(cmd == "login"), channel_name=args.channel))
    except KeyboardInterrupt:
        print("\n已退出。")
        code = 0
    sys.exit(code)


if __name__ == "__main__":
    main()
