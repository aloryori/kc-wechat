"""QQ 官方机器人通道（QQ 开放平台 + botpy SDK）。

机器人运行在独立线程（botpy 自带事件循环），与桥接主循环通过
call_soon_threadsafe / run_coroutine_threadsafe 交互。

QQ 的硬约束：每条入站消息只能被动回复有限条数（约 5 条），
因此出站做"合并缓冲 + 预算管理"：
- 出站先入队，合并窗口（1.2s）内的消息拼接成一条，减少发送次数；
- 被动预算耗尽后，低优先级消息（进度播报）丢弃，
  高优先级消息（最终回复、审批请求）挂起，等下一条入站刷新预算；
- 挂起的高优先级消息会先用"主动消息"（平台每月限量）尝试兜底。
"""
from __future__ import annotations

import asyncio
import re
import threading

from ..weixin.send import split_text

SEG_LIMIT = 1800  # QQ 单条文本安全长度
FLUSH_DELAY_S = 1.2  # 出站合并窗口
MAX_PASSIVE_PER_MSG = 5  # 每个 msg_id 的被动回复预算
AT_RE = re.compile(r"<@!\S+>")


class QQChannel:
    def __init__(self, *, appid: str, secret: str):
        self.appid = appid
        self.secret = secret
        self._loop: asyncio.AbstractEventLoop | None = None
        self._bot_loop: asyncio.AbstractEventLoop | None = None
        self._bot = None
        self._ready = threading.Event()
        self._failed: Exception | None = None
        self._emit = None
        self._log = print
        self._chats: dict[str, dict] = {}  # uid -> {kind, msg_id, seq, budget}
        self._buffers: dict[str, list[tuple[str, str]]] = {}
        self._flush_handles: dict[str, asyncio.Handle] = {}

    # ------------------------------------------------------------ 接收

    async def start(self, emit, log, stop) -> None:
        self._loop = asyncio.get_running_loop()
        self._log = log
        self._emit = lambda item: self._loop.call_soon_threadsafe(emit, item)
        threading.Thread(target=self._run_bot, daemon=True).start()
        while not stop.is_set() and not self._ready.is_set():
            await asyncio.sleep(0.5)
        if self._failed:
            raise RuntimeError(f"QQ 机器人启动失败：{self._failed}")
        while not stop.is_set():
            await asyncio.sleep(1)

    def _run_bot(self) -> None:
        # botpy 在实例化/启动时绑定当前线程的事件循环，
        # 必须在工作线程内建实例并先设置一个全新的 loop，
        # 否则会抓到桥接主循环（"This event loop is already running"）。
        import botpy

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        channel = self

        class _Bot(botpy.Client):
            async def on_ready(self):
                channel._bot_loop = asyncio.get_running_loop()
                channel._bot = self
                channel._ready.set()
                channel._log(f"QQ 机器人已上线：{getattr(self.robot, 'name', '?')}")

            async def on_c2c_message_create(self, message):
                channel._on_q_message("c2c", message.author.user_openid, message)

            async def on_group_at_message_create(self, message):
                channel._on_q_message("group", message.group_openid, message)

        try:
            bot = _Bot(intents=botpy.Intents(public_messages=True))
            bot.run(appid=self.appid, secret=self.secret)
        except Exception as e:  # noqa: BLE001
            self._failed = e
            self._ready.set()
            self._log(f"QQ 机器人线程退出：{e}")

    def _on_q_message(self, kind: str, uid: str, message) -> None:
        chat = self._chats.setdefault(uid, {"kind": kind})
        chat["msg_id"] = message.id
        chat["seq"] = 0
        chat["budget"] = MAX_PASSIVE_PER_MSG
        text = AT_RE.sub("", message.content or "").strip()
        has_media = bool(getattr(message, "attachments", None))
        self._emit({"uid": uid, "text": text, "has_media": has_media})
        # 新入站刷新了被动预算，立刻尝试发掉挂起的消息
        if self._buffers.get(uid):
            self._loop.call_soon_threadsafe(
                lambda: asyncio.ensure_future(self._flush(uid))
            )

    # ------------------------------------------------------------ 发送

    async def send_text(self, uid: str, text: str, priority: str = "high") -> None:
        self._buffers.setdefault(uid, []).append((text, priority))
        handle = self._flush_handles.get(uid)
        if handle:
            handle.cancel()
        self._flush_handles[uid] = self._loop.call_later(
            FLUSH_DELAY_S, lambda: asyncio.ensure_future(self._flush(uid))
        )

    async def _flush(self, uid: str) -> None:
        self._flush_handles.pop(uid, None)
        entries = self._buffers.pop(uid, [])
        if not entries:
            return
        chat = self._chats.get(uid)
        if not chat or not chat.get("msg_id"):
            self._log(f"QQ 尚无会话上下文，丢弃 {len(entries)} 条出站消息")
            return
        budget = chat.get("budget", 0)
        if budget <= 0:
            # 预算耗尽：低优先级直接丢弃，高优先级尝试主动消息兜底、否则挂起
            high = [t for t, p in entries if p == "high"]
            dropped = len(entries) - len(high)
            if dropped:
                self._log(f"QQ 被动预算耗尽，丢弃 {dropped} 条低优先级消息")
            for t in high:
                if not await self._post(uid, chat, t[:SEG_LIMIT], msg_id=None):
                    self._buffers.setdefault(uid, []).append((t, "high"))
            return

        text = "\n".join(t for t, _ in entries)
        segments = split_text(text, SEG_LIMIT)
        for i, seg in enumerate(segments):
            if budget <= 0:
                self._buffers.setdefault(uid, []).append(("\n".join(segments[i:]), "high"))
                break
            seq = chat.get("seq", 0) + 1
            if await self._post(uid, chat, seg, msg_id=chat["msg_id"], seq=seq):
                chat["seq"] = seq
                budget -= 1
            else:
                self._buffers.setdefault(uid, []).append(("\n".join(segments[i:]), "high"))
                break
        chat["budget"] = budget

    async def _post(self, uid: str, chat: dict, content: str, msg_id, seq: int = 1) -> bool:
        if not self._bot_loop or not self._bot:
            return False

        async def _do():
            api = self._bot.api
            if chat["kind"] == "group":
                return await api.post_group_message(
                    group_openid=uid, msg_type=0, content=content,
                    msg_id=msg_id, msg_seq=seq,
                )
            return await api.post_c2c_message(
                openid=uid, msg_type=0, content=content,
                msg_id=msg_id, msg_seq=seq,
            )

        try:
            fut = asyncio.run_coroutine_threadsafe(_do(), self._bot_loop)
            await asyncio.wrap_future(fut)
            return True
        except Exception as e:  # noqa: BLE001
            self._log(f"QQ 发送失败（{uid}）：{e}")
            return False

    async def stop(self) -> None:
        for h in self._flush_handles.values():
            h.cancel()
        if self._bot_loop and self._bot:
            try:
                asyncio.run_coroutine_threadsafe(self._bot.close(), self._bot_loop)
            except Exception:  # noqa: BLE001
                pass
