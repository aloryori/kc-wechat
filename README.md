# kc-wechat

**[中文](#中文) | [English](#english)**

---

## 中文

用手机远程遥控 Kimi Code：支持 **QQ 官方机器人**（推荐）和 **微信官方 iLink 机器人（ClawBot）**
两种通道。在 QQ / 微信里发消息就是给 Kimi Code 派活，执行进度和结果自动发回手机。

```
QQ / 微信 ←→ 官方机器人通道 ←→ kc-wechat（本程序） ←→ Kimi Code 本地服务
```

### 工作原理

- 消息侧只走官方通道（QQ 开放平台 / 微信 iLink），**不登录个人账号**，无封号风险。
- Kimi Code 侧连接本机运行中的 Kimi Code 桌面端 / `kimi web` 服务
  （KAP REST API），创建的会话会实时出现在桌面端窗口里，可以随时接管。
- ⚠️ 微信侧有"一个微信号同一时间只能连接一个 ClawBot"的限制：如果你的微信
  已经绑定了别的机器人（如 dsh-wechat），继续绑定会顶掉它。这种情况请用 QQ 通道。

### 前提

1. Python ≥ 3.10；
2. 本机运行 Kimi Code 桌面端（或 `kimi web`）；
3. QQ 通道：一个 QQ 账号（用于在开放平台创建机器人）；
   微信通道：微信已开通 ClawBot 插件功能。

### 安装

```bash
# QQ 通道（推荐）
pip install "kc-wechat[qq] @ git+https://github.com/aloryori/kc-wechat.git"

# 或本地安装
git clone https://github.com/aloryori/kc-wechat.git && cd kc-wechat
pip install -e ".[qq]"
```

### 使用：QQ 通道（推荐）

1. 打开 [QQ 开放平台](https://q.qq.com)，注册并创建一个机器人，拿到 **AppID** 和 **AppSecret**；
   在机器人设置里开启「C2C 私聊」能力，并把你的 QQ 加进使用白名单（私域机器人无需审核）。
2. 把凭据写入 `~/.kc-wechat/config.json`：

   ```json
   {
     "channel": "qq",
     "qq": { "appid": "你的AppID", "secret": "你的AppSecret" }
   }
   ```

3. 运行：

   ```bash
   kc-wechat
   ```

4. 在 QQ 里搜索你的机器人，私聊发消息即可。

### 使用：微信通道

```bash
kc-wechat --channel wechat   # 首次运行：终端出现二维码，微信扫码并确认即完成绑定
kc-wechat login              # 重新扫码绑定
kc-wechat logout             # 解除绑定
```

绑定/启动成功后程序常驻运行，给机器人发消息即可。常见指令：

| 指令 | 作用 |
| --- | --- |
| 任意文字 | 作为任务发给 Kimi Code |
| `/new` | 新建会话 |
| `/sessions` + `/use 序号` | 列出并切换会话 |
| `/ws` + `/ws 序号` | 列出并切换工作区 |
| `/model` + `/model 序号` | 列出并切换模型 |
| `/mode manual\|yolo\|auto` | 切换权限模式 |
| `/status` | 查看当前绑定状态 |
| `/stop` | 中止当前任务 |
| `/help` | 帮助 |

执行过程中如需审批或回答提问，机器人会把选项发过来，直接回复
`y` / `n` / 选项序号即可。

> QQ 通道说明：QQ 平台限制每条入站消息最多被动回复约 5 条。桥接层已做
> 出站合并与预算管理：进度播报在额度不足时会丢弃，最终回复等重要消息
> 会挂起并在你下次发消息时补发，长回复建议直接在电脑端查看完整内容。

### 配置

配置文件在 `~/.kc-wechat/config.json`（首次运行后生成）：

```json
{
  "channel": "qq",
  "qq": { "appid": "", "secret": "" },
  "permission_mode": "yolo",
  "model": null,
  "workspace_root": null,
  "allow_from": []
}
```

- `channel`：`qq` 或 `wechat`，也可用 `kc-wechat --channel qq` 临时切换
- `permission_mode`：`manual`（每步审批）/ `yolo`（常规自动，风险仍询问）/ `auto`（全自动）
- `allow_from`：允许使用的用户 ID 白名单（QQ 为 openid，微信为 ilink_user_id），空数组表示不限制

### 安全说明

- 机器人凭证保存在 `~/.kc-wechat/`（微信 token / QQ secret），请勿泄露；
- `yolo` / `auto` 模式下 Kimi Code 会自动执行文件修改和命令，
  建议只在可信的工作区使用，介意的话用 `/mode manual`；
- 桥接只连接本机 `127.0.0.1` 的 Kimi Code 服务，不暴露任何端口到公网。

### 致谢

微信协议层移植自 [pan17/dsh-wechat](https://github.com/pan17/dsh-wechat)（MIT），
上游为 Tencent openclaw-weixin（MIT）。Kimi Code 接入基于其本地服务的
KAP 运行时指南实现。详见 [NOTICE](NOTICE)。

### License

MIT

---

## English

Remote-control Kimi Code from your phone via the **official QQ bot channel** (recommended)
or the **official WeChat iLink bot (ClawBot)** channel. Sending a message in QQ / WeChat
dispatches a task to Kimi Code, and progress plus results are pushed back to your phone.

```
QQ / WeChat ←→ official bot channel ←→ kc-wechat (this program) ←→ local Kimi Code service
```

### How it works

- Messaging goes only through official channels (QQ Open Platform / WeChat iLink) —
  **no personal account login**, no risk of account bans.
- On the Kimi Code side, it connects to the local Kimi Code desktop app / `kimi web`
  service (KAP REST API). Sessions it creates appear live in the desktop window, so
  you can take over at any time.
- ⚠️ WeChat limitation: one WeChat account can only connect to a single ClawBot at a
  time. If your WeChat is already bound to another bot (e.g. dsh-wechat), binding here
  will kick that one off. Use the QQ channel in that case.

### Prerequisites

1. Python ≥ 3.10;
2. Kimi Code desktop app (or `kimi web`) running on this machine;
3. QQ channel: a QQ account (to create a bot on the open platform);
   WeChat channel: the ClawBot plugin feature enabled in WeChat.

### Installation

```bash
# QQ channel (recommended)
pip install "kc-wechat[qq] @ git+https://github.com/<your-account>/kc-wechat.git"

# or install from source
git clone <repo-url> && cd kc-wechat
pip install -e ".[qq]"
```

### Usage: QQ channel (recommended)

1. Open the [QQ Open Platform](https://q.qq.com), register and create a bot to get the
   **AppID** and **AppSecret**. Enable the "C2C private chat" capability in the bot
   settings and add your QQ to the allowlist (private bots need no review).
2. Write the credentials into `~/.kc-wechat/config.json`:

   ```json
   {
     "channel": "qq",
     "qq": { "appid": "yourAppID", "secret": "yourAppSecret" }
   }
   ```

3. Run:

   ```bash
   kc-wechat
   ```

4. Search for your bot in QQ and send it a private message.

### Usage: WeChat channel

```bash
kc-wechat --channel wechat   # first run: scan the QR code in the terminal with WeChat and confirm to bind
kc-wechat login              # re-scan to rebind
kc-wechat logout             # unbind
```

Once bound/started, the program keeps running — just message the bot. Common commands:

| Command | Action |
| --- | --- |
| any text | sent to Kimi Code as a task |
| `/new` | start a new session |
| `/sessions` + `/use <n>` | list and switch sessions |
| `/ws` + `/ws <n>` | list and switch workspaces |
| `/model` + `/model <n>` | list and switch models |
| `/mode manual\|yolo\|auto` | switch permission mode |
| `/status` | show current binding status |
| `/stop` | abort the current task |
| `/help` | help |

When an approval or a question comes up during execution, the bot sends you the
options — reply with `y` / `n` / the option number.

> QQ channel note: the QQ platform limits each inbound message to about 5 passive
> replies. The bridge batches outbound messages and manages the budget: progress
> updates are dropped when the quota runs out, while important messages such as the
> final reply are queued and resent on your next message. For long replies, view the
> full content on the computer.

### Configuration

Config file: `~/.kc-wechat/config.json` (generated on first run):

```json
{
  "channel": "qq",
  "qq": { "appid": "", "secret": "" },
  "permission_mode": "yolo",
  "model": null,
  "workspace_root": null,
  "allow_from": []
}
```

- `channel`: `qq` or `wechat`; can also be overridden temporarily with `kc-wechat --channel qq`
- `permission_mode`: `manual` (approve every step) / `yolo` (mostly automatic, risky actions still ask) / `auto` (fully automatic)
- `allow_from`: allowlist of user IDs (openid for QQ, ilink_user_id for WeChat); empty array means unrestricted

### Security notes

- Bot credentials are stored in `~/.kc-wechat/` (WeChat token / QQ secret) — do not leak them;
- In `yolo` / `auto` mode, Kimi Code will automatically modify files and run commands.
  Use it only in trusted workspaces, or switch to `/mode manual` if you prefer;
- The bridge only connects to the Kimi Code service on `127.0.0.1` and exposes no
  ports to the public internet.

### Acknowledgements

The WeChat protocol layer is ported from [pan17/dsh-wechat](https://github.com/pan17/dsh-wechat)
(MIT), whose upstream is Tencent openclaw-weixin (MIT). The Kimi Code integration is
implemented against the KAP runtime guide of its local service. See [NOTICE](NOTICE).

### License

MIT
