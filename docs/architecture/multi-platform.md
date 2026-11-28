# 跨平台边界

## 子插件加载与适配器声明

插件入口 [`__init__.py`](../../src/nonebot_plugin_jmdownloader/__init__.py) 在顶部集中声明全部 5 个依赖子插件，再声明元数据与导入内部模块：

1. `nonebot_plugin_alconna`（命令解析 `on_alconna` 与通用消息 `uniseg`）
2. `nonebot_plugin_uninfo`（跨平台会话、场景与成员角色查询）
3. `nonebot_plugin_waiter`（`关闭jm` 场景绑定二次确认）
4. `nonebot_plugin_localstore`（持久数据目录与可清理缓存目录）
5. `nonebot_plugin_apscheduler`（每周重置额度与每日清理缓存定时任务）

`inherit_supported_adapters("nonebot_plugin_alconna", "nonebot_plugin_uninfo")` 取两者支持列表的交集（共 19 个适配器），避免声明无法获取会话信息的平台。宿主负责安装和注册适配器，运行时依赖不强制安装 OneBot。

> [!NOTE]
> 在继承的 19 个适配器中，**6 个适配器**（`bilibili_live`、`console`、`dodo`、`efchat`、`minecraft`、`wxmp`）在 `nonebot_plugin_alconna.uniseg` 中没有 `File` 导出器。在这些平台上，`jm下载` / `jm下载集` 会在发送阶段触发 `SerializeFailed` 并明确提示不支持文件发送、退回预扣额度，不会降级为文本路径。

## Alconna 命令解析与输入归一化

全部 15 个命令统一通过 [`bot/handlers/common.py`](../../src/nonebot_plugin_jmdownloader/bot/handlers/common.py) 中的 `on_jm_alconna()` 封装 `on_alconna()` 注册（代码库内零 `nonebot.on_command`）：

- 统一配置 `use_cmd_start=True`、`block=True`、`auto_send_output=False`、`skip_for_unmatch=True`、`priority=5`，保留友好中文参数提示以及全部大小写/同义别名。
- 统一挂载 **`JMCommandNormalizeExtension`**（实现 `receive_wrapper`，返回新 `UniMessage` 副本而不原地修改共享消息）：
  1. 剥离消息开头空白与指向本机器人的前导 `At` 段，兼容 Discord `<@bot> /jm下载 123456`、OneBot `@bot /jm下载 123456` 以及 Telegram `@self_bot`；
  2. 剥离 Telegram `/cmd@bot_username` 命令后缀；当 `bot.username` 已知时仅剥离指向本机器人的后缀，避免误触发针对其他机器人的指令。
- **零非命令 `uninfo` 开销**：所有 matcher 均不绑定 matcher 级 `permission`（如 `SUPERUSER | ADMIN()`）或 `group_scene` rule，而是将 `require_session`、`require_group_scene`、`require_superuser`、`require_group_admin` 置于命令匹配后的前置 handler 中执行，确保普通聊天消息零 `uninfo.fetch()` 调用。
- 共享处理器和依赖仅注解 NoneBot 基类 `Bot`、`Event` 及 Alconna `Match` / `UniMessage`，不引入 OneBot 专属事件注解，避免跳过其他平台。

## 会话安全校验与 fail-closed 权限边界

### `get_safe_session` 跨场景防串台

为防范 Discord 等适配器在 `uninfo` `session_cache` 键设计或复用上可能出现的跨频道/跨私聊会话串台，[`bot/session.py`](../../src/nonebot_plugin_jmdownloader/bot/session.py) 提供 `get_safe_session(bot, event) -> Session | None`（暴露 `SafeSessionDep` 与 `VerifiedSession`）：

1. 通过当前适配器对应的 `uninfo` fetcher 调用 `fetch(bot, event)` 获取会话；
2. 对照 `uniseg.get_target(event, bot)`（含 Telegram 话题 `message_thread_id`）及事件原生 `guild_id` / `channel_id` / `group_id` 字段（安全忽略 `None`、`bool` 及 Discord `UNSET` 哨兵）核验 `session.scene` 的私聊属性、场景 ID 与父场景 ID；
3. 发现场景不一致时，清理 `fetcher.session_cache` 中与当前事件对应的缓存项并重新 `fetch` 一次再次核验；
4. 若重取后仍不匹配、无对应 fetcher 或抛出 `NotImplementedError`，一律按 fail-closed 返回 `None`。

### Fail-closed `Uninfo` 与 `QryItrface`

- **会话完整性**：所有依赖会话的命令均以 `require_session` 作为首个 handler，`get_safe_session` 返回 `None` 时立即 `await matcher.finish()`；绝不依赖 `Uninfo` 类型注解在 `None` 时触发 `TypeMisMatch` 跳过守卫（防止 Telegram `ChannelPostEvent` 等无用户/无会话事件绕过检查）。
- **角色层级校验与 Telegram 回退**：[`bot/handlers/blacklist.py`](../../src/nonebot_plugin_jmdownloader/bot/handlers/blacklist.py) 使用 `interface: Interface | None = QueryInterface()` 并在 `interface is None` 或查询抛出 `(ActionFailed, NetworkError, ApiNotAvailable, ValueError, KeyError, NotImplementedError)` 时按 fail-closed 取消操作。
  - 当 Telegram 平台上 `interface.get_member()` 返回 `None` 或空角色列表时，自动回退调用 Telegram 原生 `get_chat_member` API，将 `creator` 映射为 `OWNER (level=100)`、`administrator` 映射为 `ADMINISTRATOR (level=10)`、其他状态映射为 `MEMBER (level=1)`，与 `uninfo` 原生层级保持一致，确保管理员无法操作群主或同级管理员。
  - 非 `SUPERUSER` 管理员同样禁止对目标为 `SUPERUSER` 的用户执行拉黑或解除拉黑。

## 交互式确认（`nonebot-plugin-waiter`）

`关闭jm` 命令通过 `@waiter(waits=["message"], matcher=matcher, keep_session=False, block=True)` 实现 60 秒二次确认，替代旧的 `.got("confirm")`：

- 回调严格校验回复事件满足 `reply_bot.adapter.get_name() == origin_adapter`、`reply_bot.self_id == origin_bot_id`、`reply_event.get_user_id() == origin_user_id`，并通过 `get_safe_session()` 复核回复仍处于非私聊的同一 `origin_group_key`；
- 仅当原操作者在原场景发送精确文本 `"确认"` 时才禁用当前群，回复其他文本或超时 60 秒均明确反馈取消，防范跨场景误关闭。

## 消息、图片与文件发送

[`bot/nonebot_utils.py`](../../src/nonebot_plugin_jmdownloader/bot/nonebot_utils.py) 与各 handler 遵循 `uniseg` 规范集中处理平台差异：

- **封面图片**：查询与搜索通过 `message.image(raw=blurred, mimetype="image/jpeg")` 显式提供 MIME 类型，确保 Satori 等严格要求 `mimetype` 的导出器正常导出，且不将 `bot.self_id` 强制转为整数。
- **终结消息发送**：包含通用段（如 `At`）的终结回复统一使用 `await message.finish(target=event, bot=bot)`，走完整 `uniseg` 导出与发送路径。
- **合并转发与进度撤回**：`send_forward_msg()` 优先使用 `Reference` / `CustomNode`（`fallback=False`），仅在导出抛出 `SerializeFailed` 时逐条发送结果；发送 API 失败不降级重发。`recall_progress()` 仅在 `Receipt.recallable` 为真时尝试撤回，显式重抛 `MatcherException` 并捕获其余 `Exception`，防止 `finally:` 遮蔽 `FinishedException` 或 `CancelledError`。
- **文件上传**：OneBot V11 保留 `upload_group_file`（支持 `folder_id`）与 `upload_private_file`；其他平台使用 `UniMessage(File(path=Path(path), name=name)).send(target=event, bot=bot, fallback=False)`。下载流程在 `cache_usage()` 共享租约内完成准备、体积校验（`jmcomic_max_file_size_mb`）、发送与 `cleanup_ephemeral_output()` 临时副本回收；下载失败、文件超限、`SerializeFailed` 或网络/API/IO 失败均自动退回预扣额度。
- **平台专属管理能力**：
  - `jm设置文件夹` 与违规禁言（`set_group_ban`）仅在 `is_onebot_v11(session)` 为真时执行，其中 `jm设置文件夹` 兼容 NapCat、LLOneBot、Lagrange、go-cqhttp 的 `create_group_file_folder` 返回结构及空 `folders` 列表。
  - 其他平台普通成员违规下载仅加入当前场景黑名单；超管、管理员、群主与角色未知用户仅阻止下载，不施加惩罚；私聊中全局内容限制同样拦截但不施加群惩罚。
- **黑名单目标解析与纯文本展示**：`jm拉黑` / `jm解除拉黑` 直接从 Alconna `Match[At | str]` 解析目标用户，在纯数字 ID 平台（`onebot`、`discord`、`telegram`、`milky`、`mirai`）入库前严格校验 ASCII 数字 ID，拒绝 Telegram 普通 `@username` 入库；`jm黑名单` 改为排序后的纯文本 ID 展示，既避免群发 `@` 骚扰，也防止非法 ID 导致导出器异常。

## 状态隔离与兼容

[`bot/session.py`](../../src/nonebot_plugin_jmdownloader/bot/session.py) 统一生成持久化与缓存键，领域模型无需感知平台差异：

| 状态 | 键的来源 |
| --- | --- |
| OneBot V11 群配置、额度 | 继续使用原始群号、用户 ID，兼容已有 JSON |
| 其他平台群配置 | `adapter`、`scope`、`platform`、完整父子场景 ID 列表 |
| 其他平台额度 | `adapter`、`scope`、`platform`、用户 ID |
| 所有平台搜索会话 | `adapter`、`scope`、`platform`、机器人 ID、场景类型、完整父子场景、用户 ID |

非历史键经 JSON 编码后计算带类别前缀的 SHA-256，避免平台 ID 中的冒号、斜杠等污染文件路径。黑名单内部保存当前平台的原始用户 ID；群配置和用户额度可在同平台多机器人间共享，搜索会话严格按机器人和场景隔离。全局受限 jm 号与 tag 在所有平台的群聊与私聊中统一生效。

批量群开关命令（`jm启用群`、`jm禁用群`）按发出命令的平台解释标识：OneBot V11 仅接受纯数字群号；其他平台频道/话题支持 `父场景ID/场景ID`（多级父场景从外到内排列）。`开启jm` 直接作用当前完整场景。

## 验证入口与依据

- [`tests/bot/test_cross_platform.py`](../../tests/bot/test_cross_platform.py)：真实 OneBot V11、Telegram、Discord 事件，通过 NoneBug 验证查询、搜索翻页、单本/本子集下载、上传租约、失败退额、群开关与权限。
- [`tests/bot/test_alconna_commands.py`](../../tests/bot/test_alconna_commands.py)：覆盖全部 15 个 `on_alconna` 命令、别名、Discord `<@bot>`、Telegram `/cmd@bot`、非命令零 `uninfo` 调用、`关闭jm` 场景绑定 `waiter` 与纯文本黑名单展示。
- [`tests/bot/test_security_p0.py`](../../tests/bot/test_security_p0.py)：覆盖 P0-1..P0-5 安全回归（Discord `session_cache` 防串台、`ChannelPostEvent` fail-closed、`QueryInterface` 缺失与 Telegram `get_chat_member` 回退、全路径内容限制、并发额度 TOCTOU 与大文件体积限制）。
- [`tests/bot/test_loading.py`](../../tests/bot/test_loading.py)：验证禁止导入 OneBot 时 Telegram 宿主完整加载插件及导入期无副作用。
- [NoneBot 跨平台规范](https://nonebot.dev/docs/best-practice/multi-adapter)、[插件发布规范](https://nonebot.dev/docs/developer/plugin-publishing)。
- [Alconna 命令与通用消息](https://nonebot.dev/docs/best-practice/alconna/)、[Uninfo 接口](https://github.com/RF-Tar-Railt/nonebot-plugin-uninfo#使用)。

这些测试不连接真实平台账号；实际文件大小上限、上传权限和平台限流由部署环境决定。
