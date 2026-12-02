"""消息通道抽象。

桥接层只面向通道协议编程，微信 iLink 与 QQ 官方机器人是两种实现。

通道约定：
- start(emit, log, stop)：常驻接收循环。收到消息时调用
  emit({"uid": str, "text": str, "has_media": bool})。
  emit 必须在桥接所在的事件循环线程调用；跨线程通道自行做线程切换。
- send_text(uid, text, priority)：发送文本，通道内部负责分段与限流。
  priority="low" 表示进度类消息，通道在额度不足时可丢弃。
- stop()：优雅退出。
"""
from __future__ import annotations

from typing import Protocol


class Channel(Protocol):
    async def start(self, emit, log, stop) -> None: ...

    async def send_text(self, uid: str, text: str, priority: str = "high") -> None: ...

    async def stop(self) -> None: ...
