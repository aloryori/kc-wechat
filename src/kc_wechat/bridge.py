"""桥接主逻辑：微信消息 ←→ Kimi Code 会话。"""
from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from collections import Counter

import httpx

from .channels import Channel
from .config import load_json, save_json, state_path, log
from .kimi.client import KimiClient, KimiError

INTERACTION_TIMEOUT_S = 300
PROGRESS_INTERVAL_S = 20

HELP_TEXT = """可用命令：
/new [标题] — 新建会话
/sessions — 列出当前工作区最近会话
/use 序号 — 切换到某个会话
/ws — 列出工作区；/ws 序号 切换工作区
/model — 列出模型；/model 序号 切换模型
/mode — 查看权限模式；/mode manual|yolo|auto 切换
/status — 查看当前绑定状态
/stop — 中止当前任务
/help — 本帮助
其他文字直接作为任务发给 Kimi Code。"""

PERMISSION_MODES = {
    "manual": "手动审批（每步操作都要确认）",
    "yolo": "自动执行（风险操作仍会询问）",
    "auto": "全自动（不再询问）",
}


class Bridge:
    def __init__(self, *, http: httpx.AsyncClient, channel: Channel, kimi: KimiClient,
                 cfg: dict, save_cfg) -> None:
        self.http = http
        self.channel = channel
        self.kimi = kimi
        self.cfg = cfg
        self.save_cfg = save_cfg
        self.state: dict = load_json(state_path(), {"users": {}})
        self.state.setdefault("users", {})
        self.locks: dict[str, asyncio.Lock] = {}
        self.pending_answers: dict[str, asyncio.Queue] = {}
        self.progress_marks: dict[str, tuple[str, float]] = {}
        self.session_choices: dict[str, list[str]] = {}
        self.model_choices: dict[str, list[dict]] = {}

    # ---------------------------------------------------------------- 工具

    def save_state(self) -> None:
        save_json(state_path(), self.state)

    def user(self, uid: str) -> dict:
        return self.state["users"].setdefault(uid, {})

    async def say(self, uid: str, text: str, priority: str = "high") -> None:
        try:
            await self.channel.send_text(uid, text, priority=priority)
        except Exception as e:  # noqa: BLE001
            log(f"发送消息失败（{uid}）：{e}")

    # ---------------------------------------------------------------- 主循环

    async def run(self) -> None:
        queue: asyncio.Queue = asyncio.Queue()
        stop = asyncio.Event()
        channel_task = asyncio.create_task(
            self.channel.start(emit=queue.put_nowait, log=log, stop=stop)
        )
        log("桥接服务已启动，等待消息…（Ctrl+C 退出）")
        try:
            while True:
                item = await queue.get()
                try:
                    await self.dispatch(item)
                except Exception as e:  # noqa: BLE001
                    log(f"dispatch 出错：{e!r}")
        finally:
            stop.set()
            try:
                await self.channel.stop()
            except Exception:  # noqa: BLE001
                pass
            channel_task.cancel()
            try:
                await channel_task
            except Exception:  # noqa: BLE001
                pass

    async def dispatch(self, item: dict) -> None:
        uid = item.get("uid")
        if not uid:
            return
        allow = self.cfg.get("allow_from") or []
        if allow and uid not in allow:
            log(f"忽略未授权用户 {uid} 的消息")
            return
        text = (item.get("text") or "").strip()

        # 有待回答的审批/问题时，这条消息是“回答”而不是新任务
        if uid in self.pending_answers:
            if text:
                self.pending_answers[uid].put_nowait(text)
            return

        if not text:
            if item.get("has_media"):
                await self.say(uid, "已收到图片/文件，当前版本只处理文字指令，请发文字～")
            return

        lock = self.locks.setdefault(uid, asyncio.Lock())
        if lock.locked():
            await self.say(uid, "上一条还在处理中，这条已排队（回复 /stop 可中止当前任务）")
        asyncio.create_task(self._handle(uid, text, lock))

    async def _handle(self, uid: str, text: str, lock: asyncio.Lock) -> None:
        async with lock:
            try:
                if text.startswith("/"):
                    await self.handle_command(uid, text)
                else:
                    await self.process_prompt(uid, text)
            except Exception as e:  # noqa: BLE001
                log(f"处理消息出错（{uid}）：{e!r}")
                await self.say(uid, f"出错了：{e}")

    # ---------------------------------------------------------------- 命令

    async def handle_command(self, uid: str, text: str) -> None:
        parts = text.split(None, 1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("/help", "/帮助"):
            await self.say(uid, HELP_TEXT)
        elif cmd == "/new":
            await self.cmd_new(uid, arg)
        elif cmd == "/sessions":
            await self.cmd_sessions(uid)
        elif cmd == "/use":
            await self.cmd_use(uid, arg)
        elif cmd == "/ws":
            await self.cmd_ws(uid, arg)
        elif cmd == "/model":
            await self.cmd_model(uid, arg)
        elif cmd == "/mode":
            await self.cmd_mode(uid, arg)
        elif cmd == "/status":
            await self.cmd_status(uid)
        elif cmd == "/stop":
            await self.cmd_stop(uid)
        else:
            await self.say(uid, f"未知命令 {cmd}，回复 /help 查看全部命令")

    async def cmd_new(self, uid: str, title: str) -> None:
        st = self.user(uid)
        st.pop("session_id", None)
        self.save_state()
        sid = await self.ensure_session(uid)
        if not sid:
            return
        if title:
            try:
                await self.kimi.update_profile(sid, title=title)
            except KimiError:
                pass
        await self.say(uid, "已创建新会话，直接发消息开始。")

    async def cmd_sessions(self, uid: str) -> None:
        st = await self.ensure_workspace(uid)
        if st is None:
            await self.say(uid, "请先选择工作区：")
            await self.cmd_ws(uid, "")
            return
        items = await self.kimi.list_sessions(page_size=10)
        wid, root = st.get("workspace_id"), st.get("workspace_root")
        scoped = [
            s for s in items
            if (wid and s.get("workspace_id") == wid)
            or (root and s.get("workspace_root") == root)
        ]
        if not scoped:
            await self.say(uid, "当前工作区还没有会话，直接发消息即可创建。")
            return
        self.session_choices[uid] = [s["id"] for s in scoped]
        lines = ["最近会话："]
        for i, s in enumerate(scoped, 1):
            cur = "（当前）" if s.get("id") == st.get("session_id") else ""
            lines.append(f"{i}. {s.get('title') or '(无标题)'} {cur}")
        lines.append("回复 /use 序号 切换")
        await self.say(uid, "\n".join(lines))

    async def cmd_use(self, uid: str, arg: str) -> None:
        choices = self.session_choices.get(uid) or []
        if not arg.isdigit() or not (1 <= int(arg) <= len(choices)):
            await self.say(uid, "请先回复 /sessions 查看列表，再回复 /use 序号")
            return
        sid = choices[int(arg) - 1]
        self.user(uid)["session_id"] = sid
        self.save_state()
        await self.say(uid, "已切换会话，上下文连续，直接发消息继续。")

    async def cmd_ws(self, uid: str, arg: str) -> None:
        items = await self.kimi.get_workspaces()
        st = self.user(uid)
        if not arg:
            if not items:
                await self.say(uid, "Kimi Code 里还没有工作区，将使用桥接进程所在目录。")
                return
            lines = ["可用工作区："]
            for i, w in enumerate(items, 1):
                cur = "（当前）" if st.get("workspace_id") == w.get("id") else ""
                lines.append(f"{i}. {w.get('name') or w.get('root')} {cur}")
            lines.append("回复 /ws 序号 切换")
            await self.say(uid, "\n".join(lines))
            return
        if not arg.isdigit() or not (1 <= int(arg) <= len(items)):
            await self.say(uid, f"请输入 1-{len(items)} 的序号")
            return
        w = items[int(arg) - 1]
        st["workspace_id"] = w.get("id")
        st["workspace_root"] = w.get("root")
        st.pop("session_id", None)
        self.save_state()
        await self.say(uid, f"已切换到工作区：{w.get('name') or w.get('root')}\n会话已重置，直接发消息即可开始。")

    async def cmd_model(self, uid: str, arg: str) -> None:
        items = await self.kimi.get_models()
        if not arg:
            self.model_choices[uid] = items
            current = self.cfg.get("model")
            lines = ["可用模型："]
            for i, m in enumerate(items, 1):
                name = m.get("display_name") or m.get("model")
                cur = "（当前）" if m.get("model") == current else ""
                lines.append(f"{i}. {name} {cur}")
            lines.append("回复 /model 序号 切换")
            await self.say(uid, "\n".join(lines))
            return
        choices = self.model_choices.get(uid) or items
        if not arg.isdigit() or not (1 <= int(arg) <= len(choices)):
            await self.say(uid, f"请输入 1-{len(choices)} 的序号")
            return
        m = choices[int(arg) - 1]
        self.cfg["model"] = m.get("model")
        self.save_cfg()
        sid = self.user(uid).get("session_id")
        if sid and self.cfg["model"]:
            try:
                await self.kimi.update_profile(sid, agent_config={"model": self.cfg["model"]})
            except KimiError as e:
                log(f"同步模型到会话失败：{e}")
        await self.say(uid, f"已切换模型：{m.get('display_name') or m.get('model')}")

    async def cmd_mode(self, uid: str, arg: str) -> None:
        if not arg:
            current = self.cfg.get("permission_mode", "yolo")
            lines = [f"当前权限模式：{current}（{PERMISSION_MODES.get(current, '')}）", "", "可选："]
            lines += [f"  {k} — {v}" for k, v in PERMISSION_MODES.items()]
            lines.append("回复 /mode manual|yolo|auto 切换")
            await self.say(uid, "\n".join(lines))
            return
        if arg not in PERMISSION_MODES:
            await self.say(uid, "用法：/mode manual|yolo|auto")
            return
        self.cfg["permission_mode"] = arg
        self.save_cfg()
        sid = self.user(uid).get("session_id")
        if sid:
            try:
                await self.kimi.update_profile(sid, agent_config={"permission_mode": arg})
            except KimiError as e:
                log(f"同步权限模式到会话失败：{e}")
        await self.say(uid, f"已切换权限模式：{arg}（{PERMISSION_MODES[arg]}）")

    async def cmd_status(self, uid: str) -> None:
        st = self.user(uid)
        lines = ["当前状态："]
        lines.append(f"工作区：{st.get('workspace_root') or '（未绑定）'}")
        sid = st.get("session_id")
        if sid:
            try:
                s = await self.kimi.get_session(sid)
                activity = {"idle": "空闲", "turn": "执行中", "background": "后台任务中"}.get(
                    s.get("activity"), s.get("activity")
                )
                lines.append(f"会话：{s.get('title') or sid}（{activity}）")
            except KimiError:
                lines.append(f"会话：{sid}（已失效，发消息将自动重建）")
        else:
            lines.append("会话：（未创建，发消息自动创建）")
        model = self.cfg.get("model") or "默认"
        lines.append(f"模型：{model}")
        mode = self.cfg.get("permission_mode", "yolo")
        lines.append(f"权限模式：{mode}")
        await self.say(uid, "\n".join(lines))

    async def cmd_stop(self, uid: str) -> None:
        sid = self.user(uid).get("session_id")
        if not sid:
            await self.say(uid, "当前没有进行中的任务")
            return
        try:
            await self.kimi.cancel(sid)
            await self.say(uid, "已发送中止指令")
        except KimiError as e:
            await self.say(uid, f"中止失败：{e}")

    # ---------------------------------------------------------------- 会话

    async def ensure_workspace(self, uid: str) -> dict | None:
        st = self.user(uid)
        if st.get("workspace_id") or st.get("workspace_root"):
            return st
        default = self.cfg.get("workspace_root")
        if default:
            st["workspace_root"] = default
            self.save_state()
            return st
        items = await self.kimi.get_workspaces()
        if len(items) == 1:
            st["workspace_id"] = items[0].get("id")
            st["workspace_root"] = items[0].get("root")
            self.save_state()
            return st
        if len(items) == 0:
            st["workspace_root"] = os.getcwd()
            self.save_state()
            return st
        return None

    async def ensure_session(self, uid: str) -> str | None:
        st = await self.ensure_workspace(uid)
        if st is None:
            await self.say(uid, "你还没有绑定工作区，请先选择：")
            await self.cmd_ws(uid, "")
            return None
        sid = st.get("session_id")
        if sid:
            try:
                s = await self.kimi.get_session(sid)
                if not s.get("archived"):
                    return sid
            except KimiError:
                pass
            st.pop("session_id", None)
        agent_config: dict = {"permission_mode": self.cfg.get("permission_mode", "yolo")}
        if self.cfg.get("model"):
            agent_config["model"] = self.cfg["model"]
        sid = await self.kimi.create_session(
            workspace_id=st.get("workspace_id"),
            workspace_root=st.get("workspace_root"),
            title=f"微信遥控-{uid[-4:]}",
            agent_config=agent_config,
        )
        st["session_id"] = sid
        self.save_state()
        log(f"为 {uid} 创建会话 {sid}")
        return sid

    # ---------------------------------------------------------------- 任务

    async def process_prompt(self, uid: str, text: str) -> None:
        sid = await self.ensure_session(uid)
        if not sid:
            return
        prompt_id = f"wx-{uuid.uuid4().hex[:12]}"
        try:
            await self.kimi.post_prompt(sid, prompt_id, text)
        except KimiError as e:
            if e.code == 40401:  # 会话被删了，重建一次
                self.user(uid).pop("session_id", None)
                self.save_state()
                sid = await self.ensure_session(uid)
                if not sid:
                    return
                await self.kimi.post_prompt(sid, prompt_id, text)
            else:
                raise
        started = time.monotonic()
        await self.say(uid, "收到，开始处理…（/stop 中止）", priority="low")
        data: dict = {}
        while True:
            data = await self.kimi.wait(sid, 15000)
            interactions = data.get("pending_interactions") or []
            if interactions:
                for itx in interactions:
                    await self.handle_interaction(uid, sid, itx)
                continue
            session = data.get("session") or {}
            if session.get("activity") == "turn":
                await self.maybe_progress(uid, sid, started)
                continue
            break
        outcome = (data.get("session") or {}).get("last_turn_outcome")
        reply = await self.kimi.last_assistant_text(sid)
        if outcome and outcome != "completed":
            label = "被中断" if outcome == "interrupted" else "失败"
            reply = f"⚠️ 任务{label}\n\n{reply or '（无文字回复）'}"
        elif not reply:
            reply = "（本次没有文字回复）"
        await self.say(uid, reply)
        self.progress_marks.pop(sid, None)

    async def maybe_progress(self, uid: str, sid: str, started: float) -> None:
        now = time.monotonic()
        last_text, last_ts = self.progress_marks.get(sid, ("", 0.0))
        if now - last_ts < PROGRESS_INTERVAL_S:
            return
        try:
            turns = await self.kimi.get_turns(sid, page_size=1)
        except KimiError:
            return
        if not turns:
            return
        tools = [
            item.get("name")
            for item in (turns[-1].get("items") or [])
            if item.get("type") == "tool_call" and item.get("name")
        ]
        if not tools:
            return
        counts = Counter(tools)
        summary = "、".join(
            f"{name}×{n}" if n > 1 else name for name, n in counts.most_common(5)
        )
        text = f"⏳ 进行中：{summary}（已 {int(now - started)}s）"
        if text != last_text:
            self.progress_marks[sid] = (text, now)
            await self.say(uid, text, priority="low")

    # ---------------------------------------------------------------- 交互

    async def wait_answer(self, uid: str, timeout: float = INTERACTION_TIMEOUT_S) -> str | None:
        q: asyncio.Queue = asyncio.Queue()
        self.pending_answers[uid] = q
        try:
            return await asyncio.wait_for(q.get(), timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self.pending_answers.pop(uid, None)

    async def handle_interaction(self, uid: str, sid: str, itx: dict) -> None:
        iid = itx["interaction_id"]
        if itx.get("kind") == "approval":
            await self._handle_approval(uid, sid, iid, itx.get("request") or {})
        else:
            await self._handle_question(uid, sid, iid, itx.get("request") or {})

    async def _handle_approval(self, uid: str, sid: str, iid: str, req: dict) -> None:
        disp = req.get("tool_input_display")
        if disp is None:
            disp = ""
        elif not isinstance(disp, str):
            disp = json.dumps(disp, ensure_ascii=False, indent=2)
        if len(disp) > 800:
            disp = disp[:800] + "…"
        await self.say(
            uid,
            "🔐 需要审批\n"
            f"工具：{req.get('tool_name')}\n"
            f"操作：{req.get('action')}\n"
            f"{disp}\n\n"
            "回复：y 同意 / a 本会话都同意 / n 拒绝 / 其他文字作为拒绝理由",
        )
        ans = await self.wait_answer(uid)
        if ans is None:
            await self.kimi.reply_interaction(sid, iid, {"kind": "approval", "decision": "cancelled"})
            await self.say(uid, "超时未回复，已取消该操作")
            return
        a = ans.strip().lower()
        if a in ("y", "yes", "同意", "好", "ok"):
            payload = {"kind": "approval", "decision": "approved"}
        elif a in ("a", "all", "都同意", "总是"):
            payload = {"kind": "approval", "decision": "approved", "scope": "session"}
        elif a in ("n", "no", "拒绝", "不"):
            payload = {"kind": "approval", "decision": "rejected"}
        else:
            payload = {"kind": "approval", "decision": "rejected", "feedback": ans.strip()}
        await self.kimi.reply_interaction(sid, iid, payload)

    async def _handle_question(self, uid: str, sid: str, iid: str, req: dict) -> None:
        questions = req.get("questions") or []
        lines = ["❓ Kimi Code 想问你："]
        for qi, q in enumerate(questions, 1):
            prefix = f"问题{qi}：" if len(questions) > 1 else ""
            lines.append(f"\n{prefix}{q.get('question')}")
            for oi, opt in enumerate(q.get("options") or [], 1):
                desc = f" — {opt['description']}" if opt.get("description") else ""
                lines.append(f"  {oi}. {opt.get('label')}{desc}")
        lines.append("\n回复选项序号（多问题用逗号分隔，如 1,2）；回复其他文字作为自定义回答；回复 skip 跳过")
        await self.say(uid, "\n".join(lines))
        ans = await self.wait_answer(uid)
        if ans is None:
            await self.kimi.reply_interaction(sid, iid, {"kind": "question", "dismissed": True})
            await self.say(uid, "超时未回复，已跳过")
            return
        a = ans.strip()
        if a.lower() in ("skip", "跳过"):
            answers = {q["id"]: {"kind": "skipped"} for q in questions}
        else:
            parts = [p.strip() for p in a.replace("，", ",").split(",")]
            answers = {}
            for qi, q in enumerate(questions):
                opts = q.get("options") or []
                pick = parts[qi] if qi < len(parts) else ""
                if pick.isdigit() and 1 <= int(pick) <= len(opts):
                    answers[q["id"]] = {"kind": "single", "option_id": opts[int(pick) - 1]["id"]}
                elif pick:
                    answers[q["id"]] = {"kind": "other", "text": pick}
                else:
                    answers[q["id"]] = {"kind": "skipped"}
        await self.kimi.reply_interaction(sid, iid, {"kind": "question", "answers": answers})
