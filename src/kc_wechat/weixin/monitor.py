"""微信长轮询监听循环。

移植自 pan17/dsh-wechat src/weixin/monitor.ts（MIT）：
- getupdates 长轮询 + sync-buf 游标持久化；
- -14 会话超时：notifyStart 重建服务端会话，指数退避（5s 起，上限 5 分钟）；
- 连续失败退避，普通错误 2s 重试、连续 3 次后退到 30s。
"""
from __future__ import annotations

import asyncio

from ..config import load_json, save_json, sync_buf_path
from . import api as wx

DEFAULT_LONG_POLL_TIMEOUT_MS = 35_000
MAX_CONSECUTIVE_FAILURES = 3
BACKOFF_DELAY_S = 30
RETRY_DELAY_S = 2
RECOVERY_INITIAL_BACKOFF_S = 5
RECOVERY_MAX_BACKOFF_S = 300
RECOVERY_RETRY_AFTER_SUCCESS_S = 5
RESCAN_HINT_AFTER_FAILURES = 6


def _load_buf() -> str:
    return load_json(sync_buf_path(), {}).get("get_updates_buf") or ""


def _save_buf(buf: str) -> None:
    save_json(sync_buf_path(), {"get_updates_buf": buf})


async def _sleep(seconds: float, stop: asyncio.Event) -> None:
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        pass


async def run_monitor(
    *,
    client,
    base_url: str,
    token: str,
    on_message,
    log,
    stop: asyncio.Event,
) -> None:
    buf = _load_buf()
    log("长轮询游标已恢复" if buf else "无历史游标，从头开始拉取")

    timeout_ms = DEFAULT_LONG_POLL_TIMEOUT_MS
    failures = 0
    notify_failures = 0
    backoff_s = RECOVERY_INITIAL_BACKOFF_S
    hinted = False

    async def recover() -> bool:
        try:
            await wx.notify_start(client, base_url, token)
            log("notifyStart 成功，服务端会话已重建")
            return True
        except Exception as e:  # noqa: BLE001
            log(f"notifyStart 失败：{e}")
            return False

    while not stop.is_set():
        try:
            resp = await wx.get_updates(
                client, base_url, token, buf, timeout=timeout_ms / 1000 + 3
            )
        except wx.SessionTimeoutError:
            log("bot 会话超时（-14），尝试重建…")
            if await recover():
                failures = 0
                notify_failures = 0
                backoff_s = RECOVERY_INITIAL_BACKOFF_S
                await _sleep(RECOVERY_RETRY_AFTER_SUCCESS_S, stop)
            else:
                notify_failures += 1
                if notify_failures >= RESCAN_HINT_AFTER_FAILURES and not hinted:
                    log("notifyStart 连续失败，可能需要重新扫码绑定：kc-wechat login")
                    hinted = True
                await _sleep(backoff_s, stop)
                backoff_s = min(backoff_s * 2, RECOVERY_MAX_BACKOFF_S)
            continue
        except Exception as e:  # noqa: BLE001 - 网络错误
            failures += 1
            log(f"getupdates 出错（{failures}/{MAX_CONSECUTIVE_FAILURES}）：{e}")
            if failures >= MAX_CONSECUTIVE_FAILURES:
                failures = 0
                await _sleep(BACKOFF_DELAY_S, stop)
            else:
                await _sleep(RETRY_DELAY_S, stop)
            continue

        ret, errcode = resp.get("ret"), resp.get("errcode")
        if (ret not in (None, 0)) or (errcode not in (None, 0)):
            # -14 在 api 层已抛 SessionTimeoutError，这里是其他业务错误
            failures += 1
            log(
                f"getupdates 返回错误 ret={ret} errcode={errcode} "
                f"{resp.get('errmsg') or ''}（{failures}/{MAX_CONSECUTIVE_FAILURES}）"
            )
            if failures >= MAX_CONSECUTIVE_FAILURES:
                failures = 0
                await _sleep(BACKOFF_DELAY_S, stop)
            else:
                await _sleep(RETRY_DELAY_S, stop)
            continue

        failures = 0
        notify_failures = 0
        backoff_s = RECOVERY_INITIAL_BACKOFF_S
        hinted = False

        lp = resp.get("longpolling_timeout_ms")
        if isinstance(lp, int) and lp > 0:
            timeout_ms = lp

        new_buf = resp.get("get_updates_buf")
        if new_buf:
            _save_buf(new_buf)
            buf = new_buf

        for msg in resp.get("msgs") or []:
            if stop.is_set():
                return
            on_message(msg)
