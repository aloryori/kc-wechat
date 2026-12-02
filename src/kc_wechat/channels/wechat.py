"""微信 iLink（ClawBot 官方机器人）通道。"""
from __future__ import annotations

from ..weixin import api as wx
from ..weixin.monitor import run_monitor
from ..weixin.send import send_long

MSG_LIMIT = 3800


class WechatChannel:
    def __init__(self, *, http, token: dict):
        self.http = http
        self.token = token
        # 每个用户最近一次入站消息的 context_token（回复需携带）
        self.ctx: dict[str, str] = {}

    async def start(self, emit, log, stop) -> None:
        def on_message(msg: dict) -> None:
            if msg.get("message_type") != 1:  # 只处理用户消息
                return
            uid = msg.get("from_user_id")
            if not uid:
                return
            ctx = msg.get("context_token")
            if ctx:
                self.ctx[uid] = ctx
            texts: list[str] = []
            has_media = False
            for item in msg.get("item_list") or []:
                t = item.get("type")
                if t == 1:
                    s = (item.get("text_item") or {}).get("text") or ""
                    if s.strip():
                        texts.append(s)
                elif t:
                    has_media = True
            text = "\n".join(texts).strip()
            if text or has_media:
                emit({"uid": uid, "text": text, "has_media": has_media})

        await run_monitor(
            client=self.http,
            base_url=self.token["baseUrl"],
            token=self.token["token"],
            on_message=on_message,
            log=log,
            stop=stop,
        )

    async def send_text(self, uid: str, text: str, priority: str = "high") -> None:
        await send_long(
            self.http,
            self.token["baseUrl"],
            self.token["token"],
            uid,
            text,
            context_token=self.ctx.get(uid),
            limit=MSG_LIMIT,
        )

    async def stop(self) -> None:
        try:
            await wx.notify_stop(self.http, self.token["baseUrl"], self.token["token"])
        except Exception:  # noqa: BLE001
            pass
