"""Kimi Code KAP REST 客户端。

所有端点返回 {code, msg, data, request_id} 信封，code==0 为成功。
"""
from __future__ import annotations

import httpx


class KimiError(Exception):
    def __init__(self, code, msg, http_status=None):
        self.code = code
        self.http_status = http_status
        super().__init__(f"[{code}] {msg}")


class KimiClient:
    def __init__(self, http: httpx.AsyncClient, base_url: str, token: str):
        self.http = http
        self.base = base_url.rstrip("/")
        self.token = token

    async def _req(self, method: str, path: str, *, body=None, params=None, timeout=30.0):
        r = await self.http.request(
            method,
            f"{self.base}{path}",
            json=body,
            params=params,
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=timeout,
        )
        try:
            payload = r.json()
        except Exception:
            raise KimiError(-1, f"HTTP {r.status_code}: {r.text[:200]}", r.status_code)
        if r.status_code != 200 or payload.get("code") != 0:
            raise KimiError(
                payload.get("code", -1),
                payload.get("msg") or f"HTTP {r.status_code}",
                r.status_code,
            )
        return payload.get("data")

    # ---------------------------------------------------------------- 基础

    async def get_workspaces(self) -> list[dict]:
        return (await self._req("GET", "/api/v1/workspaces")).get("items") or []

    async def get_models(self) -> list[dict]:
        return (await self._req("GET", "/api/v1/models")).get("items") or []

    # ---------------------------------------------------------------- 会话

    async def create_session(
        self,
        *,
        workspace_id: str | None = None,
        workspace_root: str | None = None,
        title: str | None = None,
        agent_config: dict | None = None,
    ) -> str:
        body: dict = {}
        if workspace_id:
            body["workspace_id"] = workspace_id
        elif workspace_root:
            body["workspace_root"] = workspace_root
        if title:
            body["title"] = title
        if agent_config:
            body["agent_config"] = agent_config
        data = await self._req("POST", "/api/v1/sessions", body=body)
        return data["id"]

    async def get_session(self, session_id: str) -> dict:
        return await self._req("GET", f"/api/v1/sessions/{session_id}")

    async def list_sessions(self, page_size: int = 10) -> list[dict]:
        data = await self._req(
            "GET",
            "/api/v1/sessions",
            params={
                "page_size": page_size,
                "archived": "false",
                "sort": "updated_at_desc",
            },
        )
        return data.get("items") or data.get("sessions") or []

    async def update_profile(
        self,
        session_id: str,
        *,
        title: str | None = None,
        agent_config: dict | None = None,
    ) -> None:
        body: dict = {}
        if title is not None:
            body["title"] = title
        if agent_config is not None:
            body["agent_config"] = agent_config
        await self._req("POST", f"/api/v1/sessions/{session_id}/profile", body=body)

    # ---------------------------------------------------------------- 对话

    async def post_prompt(self, session_id: str, prompt_id: str, text: str) -> dict:
        return await self._req(
            "POST",
            f"/api/v1/sessions/{session_id}/prompts",
            body={"prompt_id": prompt_id, "content": [{"type": "text", "text": text}]},
        )

    async def wait(self, session_id: str, timeout_ms: int = 15000) -> dict:
        # HTTP 超时必须大于服务端最长等待（60s）
        return await self._req(
            "POST",
            f"/api/v1/sessions/{session_id}:wait",
            body={"timeout_ms": timeout_ms},
            timeout=timeout_ms / 1000 + 30,
        )

    async def cancel(self, session_id: str) -> None:
        await self._req("POST", f"/api/v1/sessions/{session_id}:cancel", body={})

    async def get_turns(self, session_id: str, page_size: int = 5) -> list[dict]:
        data = await self._req(
            "GET",
            f"/api/v1/sessions/{session_id}/agents/main/turns",
            params={"page_size": page_size},
        )
        return data.get("turns") or []

    async def last_assistant_text(self, session_id: str) -> str:
        for turn in reversed(await self.get_turns(session_id, page_size=3)):
            texts = [
                item["text"]
                for item in (turn.get("items") or [])
                if item.get("type") == "assistant_message" and item.get("text")
            ]
            if texts:
                return "\n".join(texts)
        return ""

    # ---------------------------------------------------------------- 交互

    async def reply_interaction(self, session_id: str, interaction_id: str, payload: dict) -> None:
        await self._req(
            "POST",
            f"/api/v1/sessions/{session_id}/interactions/{interaction_id}",
            body=payload,
        )
