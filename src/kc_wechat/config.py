"""路径、配置与日志。"""
from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

DEFAULT_BASE_URL = "https://ilinkai.weixin.qq.com"

DEFAULT_CONFIG = {
    # 消息通道：wechat（微信 iLink 机器人，一个微信号只能连一个）/ qq（QQ 官方机器人）
    "channel": "wechat",
    # QQ 官方机器人凭据（https://q.qq.com 注册机器人后获得）
    "qq": {"appid": "", "secret": ""},
    # 新建 Kimi 会话的权限模式：manual（每步审批）/ yolo（常规自动，风险仍询问）/ auto（全自动）
    "permission_mode": "yolo",
    # 新建会话使用的模型别名（如 "kimi-code/k3"），None 表示跟随 Kimi Code 默认
    "model": None,
    # 默认工作区目录；None 表示按工作区数量自动决定/询问
    "workspace_root": None,
    # 允许使用的用户 ID 白名单（微信为 ilink_user_id，QQ 为 openid）；空列表表示不限制
    "allow_from": [],
}


def home() -> Path:
    env = os.environ.get("KC_WECHAT_HOME")
    return Path(env) if env else Path.home() / ".kc-wechat"


def ensure_home() -> Path:
    h = home()
    h.mkdir(parents=True, exist_ok=True)
    return h


def token_path() -> Path:
    return home() / "auth" / "token.json"


def sync_buf_path() -> Path:
    return home() / "auth" / "sync-buf.json"


def qr_png_path() -> Path:
    return home() / "auth" / "login-qr.png"


def state_path() -> Path:
    return home() / "state.json"


def config_path() -> Path:
    return home() / "config.json"


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    cfg.update(load_json(config_path(), {}))
    return cfg


def save_config(cfg: dict) -> None:
    save_json(config_path(), cfg)


def log(msg: str) -> None:
    line = f"[{datetime.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    try:
        with open(home() / "bridge.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
