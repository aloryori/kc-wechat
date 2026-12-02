"""微信扫码登录流程 + token 持久化。

移植自 pan17/dsh-wechat src/weixin/auth.ts（MIT）。
"""
from __future__ import annotations

import asyncio
import datetime
import time

from ..config import qr_png_path, save_json, load_json, token_path
from . import api as wx


def load_token() -> dict | None:
    data = load_json(token_path(), None)
    if isinstance(data, dict) and data.get("token") and data.get("baseUrl"):
        return data
    return None


def save_token(data: dict) -> None:
    save_json(token_path(), data)


def clear_token() -> None:
    for p in (token_path(),):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            pass


def _render_qr(url: str, log) -> None:
    """终端打印二维码，同时保存 PNG 备用。"""
    try:
        import qrcode

        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make()
        qr.print_ascii(invert=True)
        try:
            img = qr.make_image()
            path = qr_png_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(path))
            log(f"二维码图片已保存：{path}（终端扫不出来可打开此图片扫码）")
        except Exception:
            pass
    except ImportError:
        log(f"（未安装 qrcode 包）请打开链接扫码：{url}")


async def login(http, base_url: str, log, bot_type: str = "3", timeout_s: int = 300) -> dict:
    """扫码登录，成功返回 token 数据并落盘。"""
    log("开始微信扫码绑定…")
    qr = await wx.get_bot_qrcode(http, base_url, bot_type)
    qrcode_id = qr["qrcode"]
    log("请用微信扫描下方二维码，并在手机上确认：")
    _render_qr(qr["qrcode_img_content"], log)
    log(f"二维码链接：{qr['qrcode_img_content']}")

    deadline = time.monotonic() + timeout_s
    refresh = 0
    scanned = False
    while time.monotonic() < deadline:
        try:
            status = await wx.get_qrcode_status(http, base_url, qrcode_id)
        except Exception as e:  # noqa: BLE001 - 网络抖动不终止登录
            log(f"查询扫码状态失败（{e}），3 秒后重试…")
            await asyncio.sleep(3)
            continue
        s = status.get("status")
        if s == "scaned":
            if not scanned:
                log("已扫码，请在微信上点击确认…")
                scanned = True
        elif s == "expired":
            refresh += 1
            if refresh > 3:
                raise RuntimeError("二维码多次过期，请重试")
            log(f"二维码已过期，正在刷新（{refresh}/3）…")
            qr = await wx.get_bot_qrcode(http, base_url, bot_type)
            qrcode_id = qr["qrcode"]
            _render_qr(qr["qrcode_img_content"], log)
            log(f"二维码链接：{qr['qrcode_img_content']}")
            scanned = False
        elif s == "confirmed":
            data = {
                "token": status["bot_token"],
                "baseUrl": status.get("baseurl") or base_url,
                "accountId": status.get("ilink_bot_id"),
                "userId": status.get("ilink_user_id"),
                "savedAt": datetime.datetime.now().isoformat(timespec="seconds"),
            }
            save_token(data)
            log(f"绑定成功！Bot ID: {data['accountId']}")
            log(f"凭证已保存：{token_path()}")
            return data
        await asyncio.sleep(1.5)
    raise RuntimeError(f"登录超时（{timeout_s} 秒）")
