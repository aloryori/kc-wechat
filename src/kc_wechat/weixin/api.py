"""微信 iLink HTTP API 客户端。

移植自 pan17/dsh-wechat src/weixin/api.ts（MIT）。
"""
from __future__ import annotations

import asyncio
import base64
import secrets
from urllib.parse import quote

import httpx

CHANNEL_VERSION = "1.0.2"
SESSION_EXPIRED_ERRCODE = -14


class SessionTimeoutError(Exception):
    """iLink 网关返回 -14：bot 会话已失效，需 notify_start 重建。"""


class IlinkApiError(Exception):
    """iLink 在 HTTP 200 包体里返回的业务错误。"""

    def __init__(self, endpoint: str, ret=None, errcode=None, errmsg=None):
        self.endpoint = endpoint
        self.ret = ret
        self.errcode = errcode
        self.errmsg = errmsg
        status = f"ret={ret}" if ret is not None else f"errcode={errcode}"
        super().__init__(f"{endpoint}: {status} {errmsg or ''}".strip())


def is_message_limit_error(err) -> bool:
    """连续发送限频：HTTP 200 + {ret: -2, errmsg: "prepare failed"}。"""
    return (
        isinstance(err, IlinkApiError)
        and (err.ret == -2 or err.errcode == -2)
        and (err.errmsg or "").strip().lower() == "prepare failed"
    )


def is_invalid_request_error(err) -> bool:
    if not isinstance(err, IlinkApiError):
        return False
    if err.ret == -1 or err.errcode == -1:
        return True
    return "invalid request" in (err.errmsg or "").lower()


def _random_uin() -> str:
    return base64.b64encode(str(secrets.randbits(32)).encode()).decode()


def _headers(token: str | None = None) -> dict:
    h = {
        "Content-Type": "application/json",
        "AuthorizationType": "ilink_bot_token",
        "X-WECHAT-UIN": _random_uin(),
    }
    if token and token.strip():
        h["Authorization"] = f"Bearer {token.strip()}"
    return h


def _raise_if_session_timeout(data) -> None:
    if isinstance(data, dict) and (
        data.get("errcode") == SESSION_EXPIRED_ERRCODE
        or data.get("ret") == SESSION_EXPIRED_ERRCODE
    ):
        raise SessionTimeoutError(data.get("errmsg") or "session timeout")


NETWORK_ERROR_MESSAGE = "网络异常，无法连接微信服务器，请检查网络后重试"


async def api_get(client: httpx.AsyncClient, base_url: str, path: str, token=None, timeout: float = 20):
    url = f"{base_url.rstrip('/')}/{path}"
    try:
        r = await client.get(url, headers=_headers(token), timeout=timeout)
    except httpx.HTTPError as e:
        raise RuntimeError(NETWORK_ERROR_MESSAGE) from e
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
    return r.json()


async def api_post(
    client: httpx.AsyncClient,
    base_url: str,
    endpoint: str,
    body: dict,
    token=None,
    timeout: float = 15.0,
    retries: int = 2,
    base_delay: float = 1.0,
):
    url = f"{base_url.rstrip('/')}/{endpoint}"
    payload = {**body, "base_info": {"channel_version": CHANNEL_VERSION}}
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            r = await client.post(url, json=payload, headers=_headers(token), timeout=timeout)
            if r.status_code != 200:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200]}")
            data = r.json() if r.text.strip() else {}
            _raise_if_session_timeout(data)
            return data
        except (SessionTimeoutError, httpx.TimeoutException):
            raise
        except Exception as e:  # noqa: BLE001 - 网络错误统一重试
            last = e
            if attempt >= retries:
                break
            await asyncio.sleep(base_delay * (2**attempt))
    raise last  # type: ignore[misc]


async def get_bot_qrcode(client, base_url, bot_type: str = "3") -> dict:
    return await api_get(client, base_url, f"ilink/bot/get_bot_qrcode?bot_type={bot_type}")


async def get_qrcode_status(client, base_url, qrcode: str) -> dict:
    # 该接口服务端会挂起长轮询直到状态变化，不能套短超时
    return await api_get(
        client,
        base_url,
        f"ilink/bot/get_qrcode_status?qrcode={quote(qrcode, safe='')}",
        timeout=90,
    )


async def get_updates(client, base_url, token, buf: str, timeout: float = 38.0) -> dict:
    """长轮询。客户端超时按“无新消息”处理，与参考实现一致。"""
    try:
        return await api_post(
            client,
            base_url,
            "ilink/bot/getupdates",
            {"get_updates_buf": buf},
            token,
            timeout=timeout,
            retries=0,
        )
    except httpx.TimeoutException:
        return {"ret": 0, "msgs": []}


async def send_message(client, base_url, token, msg: dict, retries: int = 2) -> None:
    resp = await api_post(
        client, base_url, "ilink/bot/sendmessage", {"msg": msg}, token, retries=retries
    )
    ret, errcode = resp.get("ret"), resp.get("errcode")
    if (ret is not None and ret != 0) or (errcode is not None and errcode != 0):
        raise IlinkApiError("ilink/bot/sendmessage", ret, errcode, resp.get("errmsg"))


async def notify_start(client, base_url, token, timeout: float = 10.0) -> None:
    await api_post(
        client,
        base_url,
        "ilink/bot/msg/notifystart",
        {},
        token,
        timeout=timeout,
        retries=0,
    )


async def notify_stop(client, base_url, token, timeout: float = 10.0) -> None:
    await api_post(
        client,
        base_url,
        "ilink/bot/msg/notifystop",
        {},
        token,
        timeout=timeout,
        retries=0,
    )
