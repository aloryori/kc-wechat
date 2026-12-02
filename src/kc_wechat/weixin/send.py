"""微信消息发送与长文本分段。

分段算法移植自 pan17/dsh-wechat src/weixin/send.ts（MIT）：
代码块与表格视为原子单元，切分时重复各自的定界符，
保证每一段在微信里仍是合法 Markdown。Python 的 len() 按码点计数，
与参考实现的 code-point 预算语义一致。
"""
from __future__ import annotations

import asyncio
import math
import re
import uuid

from . import api as wx

BOT_MESSAGE_TYPE = 2
BOT_MESSAGE_STATE_FINISH = 2
TEXT_ITEM_TYPE = 1

_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def sanitize(text: str) -> str:
    """替换孤立的 UTF-16 代理项；iLink 会因它们拒绝整条消息。"""
    out: list[str] = []
    i = 0
    while i < len(text):
        c = ord(text[i])
        if 0xD800 <= c <= 0xDBFF:
            if i + 1 < len(text) and 0xDC00 <= ord(text[i + 1]) <= 0xDFFF:
                out.append(text[i : i + 2])
                i += 2
            else:
                out.append("�")
                i += 1
        elif 0xDC00 <= c <= 0xDFFF:
            out.append("�")
            i += 1
        else:
            out.append(text[i])
            i += 1
    return "".join(out)


async def send_text(
    client,
    base_url: str,
    token: str,
    to: str,
    text: str,
    context_token: str | None = None,
    retries: int = 2,
) -> str:
    client_id = f"kc-wechat-{uuid.uuid4()}"
    msg = {
        "from_user_id": "",
        "to_user_id": to,
        "client_id": client_id,
        "message_type": BOT_MESSAGE_TYPE,
        "message_state": BOT_MESSAGE_STATE_FINISH,
        "item_list": [{"type": TEXT_ITEM_TYPE, "text_item": {"text": sanitize(text)}}],
    }
    if context_token:
        msg["context_token"] = context_token
    # 限频（prepare failed）时稍等重试一次
    for attempt in range(2):
        try:
            await wx.send_message(client, base_url, token, msg, retries=retries)
            return client_id
        except Exception as e:  # noqa: BLE001
            if wx.is_message_limit_error(e) and attempt == 0:
                await asyncio.sleep(2)
                continue
            raise
    return client_id


async def send_long(
    client,
    base_url: str,
    token: str,
    to: str,
    text: str,
    context_token: str | None = None,
    limit: int = 3800,
) -> None:
    for seg in split_text(text, limit):
        await send_text(client, base_url, token, to, seg, context_token)
        await asyncio.sleep(0.3)


# ---------------------------------------------------------------- 分段


def split_text(text: str, limit: int = 3800) -> list[str]:
    if limit < 1:
        limit = 1
    if len(text) <= limit:
        return [text]
    width = min(limit, 8)
    if limit <= width + 3:
        return _pack(text, lambda i: "", limit)
    sized = _pack(text, lambda i: " " * width, limit)
    total = len(sized)
    if total <= 1:
        return _pack(text, lambda i: "", limit)
    return _pack(text, lambda i: f"（{i + 1}/{total}）".ljust(width), limit)


def _fence_run(line: str) -> int:
    m = _FENCE_RE.match(line)
    return len(m.group(1)) if m else 0


def _is_table_row(row: str) -> bool:
    t = row.strip()
    return t.startswith("|") and t.endswith("|") and len(t) >= 2


def _is_table_separator(row: str) -> bool:
    if not _is_table_row(row):
        return False
    inner = row.strip()[1:-1]
    if not inner:
        return False
    return all(re.fullmatch(r":?-{1,}:?", cell.strip()) for cell in inner.split("|"))


def _read_block(lines: list[str], start: int):
    """返回 (end_index, block)；block = (kind, payload)。"""
    line = lines[start]
    fence = _fence_run(line)
    if fence > 0:
        marker = line.lstrip()[0]
        close = -1
        for i in range(start + 1, len(lines)):
            candidate = lines[i]
            run = _fence_run(candidate)
            if (
                run >= fence
                and candidate.lstrip()[:1] == marker
                and candidate.strip() == candidate.lstrip()[:run]
            ):
                close = i
                break
        last = close if close != -1 else len(lines) - 1
        return last, (
            "fence",
            {
                "fence": line,
                "body": "\n".join(lines[start + 1 : last]),
                "close": lines[close] if close != -1 else marker * fence,
            },
        )
    if _is_table_row(line) and start + 1 < len(lines) and _is_table_separator(lines[start + 1]):
        end = start + 1
        while end + 1 < len(lines) and _is_table_row(lines[end + 1]):
            end += 1
        return end, (
            "table",
            {"header": line, "separator": lines[start + 1], "rows": lines[start + 2 : end + 1]},
        )
    return start, ("text", {"text": line})


def _segment_blocks(text: str) -> list[tuple[str, dict]]:
    lines = text.split("\n")
    blocks: list[tuple[str, dict]] = []
    pending: list[str] = []

    def flush():
        if not pending:
            return
        joined = "\n".join(pending).strip("\n")
        if joined:
            blocks.append(("text", {"text": joined}))
        pending.clear()

    i = 0
    while i < len(lines):
        end, block = _read_block(lines, i)
        if block[0] == "text":
            pending.append(block[1]["text"])
        else:
            flush()
            blocks.append(block)
        i = end + 1
    flush()
    return blocks


def _encode_block(kind: str, payload: dict) -> str:
    if kind == "text":
        return payload["text"]
    if kind == "fence":
        return f"{payload['fence']}\n{payload['body']}\n{payload['close']}"
    return "\n".join([payload["header"], payload["separator"], *payload["rows"]])


def _choose_break(text: str, budget: int) -> int:
    hard = min(len(text), budget)
    min_ok = max(1, math.ceil(hard * 0.55))
    for needle in ("\n\n", "\n", " "):
        if hard >= len(needle):
            idx = text.rfind(needle, 0, hard - len(needle) + 1)
            if idx > 0 and idx >= min_ok:
                return idx + len(needle)
    return hard


def _split_plain(text: str, budget: int) -> list[str]:
    pieces: list[str] = []
    remaining = text
    while remaining:
        if len(remaining) <= budget:
            pieces.append(remaining)
            break
        cut = _choose_break(remaining, budget)
        chunk = remaining[:cut].rstrip()
        rest = remaining[cut:].lstrip()
        if chunk:
            pieces.append(chunk)
        remaining = rest
    return pieces


def _split_atomic(kind: str, payload: dict, budget: int) -> list[str]:
    if kind == "fence":
        open_ = f"{payload['fence']}\n"
        close_ = f"\n{payload['close']}"
        if budget <= len(open_ + close_) + 1:
            return [_encode_block(kind, payload)]
        inner = max(1, budget - len(open_) - len(close_))
        chunks = _split_plain(payload["body"], inner)
        out = []
        for i, chunk in enumerate(chunks):
            if i == len(chunks) - 1 and chunk == "":
                continue
            out.append(open_ + chunk.lstrip("\n") + close_)
        return out or [_encode_block(kind, payload)]
    # table
    head = f"{payload['header']}\n{payload['separator']}"
    if budget <= len(head) + 1:
        return [_encode_block(kind, payload)]
    row_budget = max(1, budget - len(head) - 1)
    rows: list[str] = []
    for row in payload["rows"]:
        rows.extend(_split_plain(row, row_budget))
    if not rows:
        return [_encode_block(kind, payload)]
    return [f"{head}\n{row}" for row in rows]


def _pack(text: str, prefix_for, limit: int) -> list[str]:
    fixed = len(prefix_for(0))
    available = limit - fixed
    pieces: list[str] = []
    current: list[str] = []

    def emit():
        if current:
            pieces.append("\n".join(current))
            current.clear()

    for kind, payload in _segment_blocks(text):
        encoded = _encode_block(kind, payload)
        current_len = len("\n".join(current))
        current_cost = current_len + 1 if current else 0
        if current and current_cost + len(encoded) <= available:
            current.append(encoded)
            continue
        if available <= 0 or len(encoded) <= available:
            emit()
            current.append(encoded)
            continue
        min_len = math.ceil(available * 0.55)
        if len(encoded) < min_len:
            hard = _split_plain(
                payload["text"] if kind == "text" else encoded, available
            )
            if len(hard) == 1:
                emit()
                current.append(encoded)
            else:
                emit()
                current.append(hard[0])
                pieces.extend(hard[1:])
            continue
        parts = (
            _split_plain(payload["text"], available)
            if kind == "text"
            else _split_atomic(kind, payload, available)
        )
        current_len = len("\n".join(current))
        for i, piece in enumerate(parts):
            is_last = i == len(parts) - 1
            if (
                not is_last
                and len(piece) < min_len
                and current
                and current_len + 1 + len(piece) <= available
            ):
                current.append(piece)
                current_len = len("\n".join(current))
                continue
            emit()
            current.append(piece)
            current_len = len(piece)
    emit()
    return [prefix_for(i) + piece for i, piece in enumerate(pieces)]
