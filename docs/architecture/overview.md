# 架构总览

## 系统边界

`nonebot-plugin-jmdownloader` 是跨平台 NoneBot 插件，支持的适配器继承自 Alconna 与 Uninfo 的交集（共 19 个）。全部 15 个命令通过 `nonebot-plugin-alconna`（`on_alconna`）注册，接收查询、搜索、下载、群配置和限制管理指令；通过 `jmcomic` 获取元数据与图片，转换为 PDF 或 ZIP 后借助 Alconna `uniseg` 发送，OneBot V11 保留群文件夹和私聊文件原生上传 API。

插件自身不实现协议端传输、JM 站点客户端、调度器或平台数据目录；这些能力分别来自宿主适配器、`jmcomic`、`nonebot_plugin_apscheduler` 和 `nonebot_plugin_localstore`。Alconna 负责命令解析与通用消息导出，Uninfo 负责场景与成员角色信息，`nonebot_plugin_waiter` 负责交互式二次确认。

## 组件与职责

| 区域 | 主要职责 | 不应承担 |
|---|---|---|
| [`__init__.py`](../../src/nonebot_plugin_jmdownloader/__init__.py) | 集中声明 5 个子插件 `require()`、插件元数据、导入依赖钩子与 handler 完成命令注册（零导入期 I/O） | 业务流程、磁盘迁移和文件处理 |
| [`config.py`](../../src/nonebot_plugin_jmdownloader/config.py) | Pydantic 配置模型、范围校验、默认值、废弃字段优先级、隐藏敏感 `repr` 与 `.env` 输入规范化 | 访问网络或写运行时状态 |
| [`bot/dependencies.py`](../../src/nonebot_plugin_jmdownloader/bot/dependencies.py) | 懒加载服务工厂、单用户下载锁、`@driver.on_startup` / `@driver.on_shutdown` 生命周期钩子与 Alconna 参数依赖 | 下载格式细节 |
| [`bot/handlers/`](../../src/nonebot_plugin_jmdownloader/bot/handlers/) | 15 个 `on_alconna` 命令与输入归一化扩展、权限/黑名单/限制检查链、`waiter` 确认、下载事务编排与命名空间定时任务 | 直接操作 JM 插件配置或持久化格式 |
| [`bot/nonebot_utils.py`](../../src/nonebot_plugin_jmdownloader/bot/nonebot_utils.py)、[`bot/session.py`](../../src/nonebot_plugin_jmdownloader/bot/session.py) | 通用消息、文件发送、OneBot 特有上传、`get_safe_session` 跨场景校验、fail-closed 会话依赖与跨平台状态键 | 下载实现和持久化格式 |
| [`core/`](../../src/nonebot_plugin_jmdownloader/core/) | 枚举、群/用户/限制领域模型（含双向 ID、忽略大小写 tag 匹配与配额预扣/退回规则）、搜索会话翻页规则 | NoneBot、网络和文件 I/O |
| [`infra/atomic_io.py`](../../src/nonebot_plugin_jmdownloader/infra/atomic_io.py) | 跨平台原子字节写入（唯一临时文件 + `fsync` + 带 Windows 重试的 `os.replace`），替代 `boltons.atomic_save` | 业务序列化格式 |
| [`infra/data_manager.py`](../../src/nonebot_plugin_jmdownloader/infra/data_manager.py) | msgspec JSON 读写、原子保存、群 ID 路径边界校验、损坏文件备份恢复、群配置懒加载与按资源锁异步持久化 | 命令权限判断 |
| [`infra/search_session.py`](../../src/nonebot_plugin_jmdownloader/infra/search_session.py) | 有界 `TTLCache` 用户搜索会话缓存（默认上限 2048，TTL 30 分钟）与按用户分页互斥锁 | 持久化历史搜索 |
| [`infra/jm_service.py`](../../src/nonebot_plugin_jmdownloader/infra/jm_service.py) | 线程安全 JM client、后台预热/登录、清单化下载、共享 `httpx.AsyncClient` 封面获取、临时 MD5 副本回收与输出准备异步门面 | 平台消息发送与额度扣减 |
| [`infra/jm_option.py`](../../src/nonebot_plugin_jmdownloader/infra/jm_option.py) | 基于 `_LiteralJmOption.construct` 的结构化 option 构造（禁用 `${ENV}` 展开）和请求级密码插件深拷贝 | 缓存生命周期 |
| [`infra/output_cache.py`](../../src/nonebot_plugin_jmdownloader/infra/output_cache.py) | 缓存读写锁、路径包含校验、最终输出路径锁、章节级 `lock_photos` 锁、复用/重建与逐项容错清理 | 消息协议和用户策略 |
| [`infra/output_password.py`](../../src/nonebot_plugin_jmdownloader/infra/output_password.py) | 密码模板解析与实际 PDF/ZIP 完整状态验证（含 ZIP 512 MiB 校验上限） | 下载编排或用户秘密管理 |
| [`infra/image_utils.py`](../../src/nonebot_plugin_jmdownloader/infra/image_utils.py)、[`infra/pdf_utils.py`](../../src/nonebot_plugin_jmdownloader/infra/pdf_utils.py) | 限像素/缩略图封面模糊（`ImageProcessingError`）与流式 PDF 唯一 MD5 副本生成 | 业务授权和缓存决策 |
| [`migration.py`](../../src/nonebot_plugin_jmdownloader/migration.py) | 启动阶段原子迁移旧 JSON 数据（严格清洗、路径安全校验、内存往返校验、失败回滚与非覆盖 `.bak` 备份） | 运行期配置变更 |

## 运行时组装与生命周期

插件严格隔离**模块导入期**与**启动/运行期**，确保导入阶段不产生任何磁盘写入或网络请求：

### 导入阶段（零磁盘/网络副作用）

1. `__init__.py` 顶部集中调用全部 5 个子插件 `require()`：`nonebot_plugin_alconna`、`nonebot_plugin_uninfo`、`nonebot_plugin_waiter`、`nonebot_plugin_localstore`、`nonebot_plugin_apscheduler`；
2. 声明 `__plugin_meta__`，使用 `inherit_supported_adapters("nonebot_plugin_alconna", "nonebot_plugin_uninfo")` 计算适配器交集；
3. 导入 `bot/dependencies.py`，仅注册 `@driver.on_startup` 与 `@driver.on_shutdown` 生命周期钩子，不立即构造服务实例；
4. 导入 `bot/handlers/*`，完成 15 个 `on_alconna` 命令与 2 个命名空间定时任务的注册。

### 启动、运行与停机阶段

1. **`@driver.on_startup` 有序初始化**：
   - 先在工作线程执行 `run_migration()` 检测并原子迁移旧格式数据；
   - 随后在工作线程依次初始化共享 `DataManager`（读取 `restriction.json`、`user.json`）与 `JMService`（构造结构化 `_LiteralJmOption` 与 `OutputCache`）；
   - 初始化共享 `SessionCache`；
   - 创建非阻塞后台任务，依次执行 `jm.warmup()` 与 `jm.login_if_configured()`（配置了账号密码时在工作线程登录并将 cookies 同步至 photo/album 双 client），不阻塞 Bot 启动。
   - 在无 lifespan 的测试环境中，`Depends` 懒加载工厂（`get_data_manager`、`get_jm_service`、`get_sessions`）仍可按需安全初始化。
2. **命令执行**：handler 通过 `Depends` 获取共享服务与 `VerifiedSession`；所有会话、权限与限制检查均在命令匹配后执行，普通聊天不触发 `uninfo` 调用；下载流程在单用户互斥锁与缓存共享租约内完成预扣、准备、体积校验、上传与临时副本清理。
3. **定时维护**：`bot/handlers/scheduled.py` 通过 `scheduler.add_job()` 注册两个命名空间任务，均配置 `replace_existing=True`、`misfire_grace_time=3600`、`coalesce=True`、`max_instances=1`，运行时动态调用工厂获取服务并记录完整异常日志：
   - `jmdownloader_reset_user_limits`：每周一 00:00 重置已记录用户的下载次数，并通过 `await dm.save_users_async()` 异步落盘；
   - `jmdownloader_clear_cache_dir`：每天 03:00 调用 `await jm.clear_cache()` 等待活跃缓存租约退出后独占清理缓存目录。
4. **`@driver.on_shutdown` 资源清理**：取消尚未完成的后台预热/登录任务，并在 `JMService` 已初始化时调用 `await jm.aclose()` 关闭共享 `httpx.AsyncClient`。

同步 `jmcomic` 调用、文件校验与原子落盘统一通过 `asyncio.to_thread()` 离开事件循环，避免阻塞异步调度。

## 状态与生命周期

### 持久业务数据

由 `nonebot_plugin_localstore.get_plugin_data_dir()` 决定根目录：

```text
data_dir/
├── groups/<group_id>.json   # 群启用状态、文件夹和群黑名单
├── restriction.json        # 全局受限 ID 与 tag
└── user.json               # 已记录用户的剩余下载次数
```

- `DataManager` 初始化时加载 `restriction.json` 与 `user.json`，群配置按需懒加载到内存；对 `group_id` 执行严格路径安全校验（拒绝空值、路径分隔符、`..`、控制字符及目录外解析路径）。
- 若任意 JSON 损坏或结构非法，`_load()` 记录错误、将其备份为 `<file>.corrupt.<ts>`（不覆盖已有备份）并回退默认空模型，避免阻塞启动或请求。
- 所有持久化统一调用 `infra/atomic_io.py:atomic_write_bytes()`，异步写入由按资源粒度的跨事件循环安全 `asyncio.Lock` 保护。
- 旧版 `jmcomic_data.json`、`group.json` 或 `config.json` 仅在 `restriction.json` 不存在时迁移：先在内存完成类型清洗与 `msgspec` 往返校验，再按序原子落盘并将 `restriction.json` 作为最后写入的提交标记，任一失败全量回滚；成功后原子重命名为不覆盖旧备份的 `.bak` / `.bak.N`。
- OneBot V11 继续使用原始群号/用户 ID；其他平台的群配置键和额度键由适配器、scope、platform 及完整场景/用户 ID 经 SHA-256 派生。详情见[跨平台边界](multi-platform.md)。

### 临时缓存

由 `nonebot_plugin_localstore.get_plugin_cache_dir()` 决定根目录，包含 JM 图片目录、最终 PDF/ZIP 和开启 `jmcomic_modify_real_md5` 时产生的短暂唯一 MD5 PDF 副本（`<name>_md5_<8hex>.pdf`）。

- ZIP 打包显式保留原图片供重叠请求复用；并发重叠的章节图片目录写入通过 `OutputCache.lock_photos()` 串行保护。
- 临时 MD5 PDF 副本在上传结束后的 `finally:` 中由 `JMService.cleanup_ephemeral_output()` 立即删除，绝不删除标准缓存文件。
- 每天 03:00 的清理在持有缓存写锁后保留根目录本身，逐项自底向上清理子条目并清空 `JmAlbumDetail`/`JmPhotoDetail` 的 `getindex` 缓存；缓存仍属可丢弃状态，不得存放业务持久数据。
- 缓存不保存额外密码状态 sidecar，每次准备直接以当前密码打开目标文件验证，不匹配即重建。详细规则见[输出准备流程](flows/output-preparation.md)。

### 内存状态

- 搜索会话按平台、机器人、场景类型、完整父子场景和用户隔离，采用有界 `TTLCache`（默认最大 2048 条、TTL 30 分钟），并配按用户弱引用分页锁；
- `DataManager` 缓存已访问的群配置及按资源粒度的跨事件循环异步锁；
- `bot/dependencies.py` 维护单用户粒度的弱引用下载互斥锁（`get_user_download_lock`）；
- `JMService` 持有基础 `_LiteralJmOption`、受 `threading.Lock` 保护的 client 缓存与共享 `httpx.AsyncClient`；
- `OutputCache` 持有进程内 `aiorwlock` 读写锁、按 `Path.resolve()` 索引的输出路径锁表以及按 `photo_id` 索引的章节锁表，锁表在最后一个使用者退出后自动清理。

上述状态均仅在单 Bot 进程内协调；多进程或多实例共享同一缓存/数据目录不在当前支持范围内。

## 关键运行流

- **查询**：命令归一化 → 安全会话/开关/黑名单检查 → `JMService.get_photo`（及可选 `get_album_from_photo`）→ 全局内容限制检查（不施加群惩罚）→ 封面下载与安全模糊 → Alconna 通用消息（合并转发或逐条发送）；
- **搜索与翻页**：安全会话/开关/黑名单检查 → 用户分页锁 → `JMService.search` → `SearchSession` 缓存 ID 与翻页位置 → 受信号量（5）限流获取详情 → 先判全局限制（受限跳过封面下载）再获取并模糊封面 → 合并转发或逐条发送 → 推进页码并刷新 TTL；
- **下载（单本 / 本子集）**：安全会话/开关/黑名单/额度预检 → 全局内容限制（私聊与群聊均拦截，双向 ID + 忽略大小写 tag，先于页数检查）→ 页数限制（单本与本子集统一检查，超管豁免）→ 单用户下载锁 + 原子预扣额度 → 取得[缓存共享租约](flows/cache-lifecycle.md) → [准备并验证输出](flows/output-preparation.md) → 文件体积校验（`jmcomic_max_file_size_mb`，超管豁免）→ 发送真实文件 → `finally:` 清理临时 MD5 副本 → 释放租约；任一失败或取消自动退回预扣额度；
- **管理**：安全会话/场景/角色权限检查（`关闭jm` 经 60 秒场景绑定 `waiter` 二次确认；黑名单操作经 fail-closed `QueryInterface` 与 Telegram `get_chat_member` 回退）→ `DataManager` → 异步原子 JSON 写入；
- **定时维护**：每周一 00:00 重置下载次数；每天 03:00 独占清理下载缓存与实体缓存。

## 质量目标和约束

- 导入期零磁盘/网络副作用，所有依赖子插件在入口统一 `require()`；
- 安全检查全部遵循 fail-closed 原则：会话异常、角色查询失败或无法导出文件均明确拒绝，不静默放行或降级；
- 配置升级默认不改变现有输出（ZIP/PDF 密码均默认关闭），要求加密时禁止静默降级为明文；
- 最终输出路径锁与 `lock_photos` 章节锁按固定顺序嵌套在缓存共享租约内部，且所有缓存/数据路径均经严格目录包含校验；
- 同步 `jmcomic`、文件校验、媒体处理与原子落盘均通过 `asyncio.to_thread()` 执行，当前不提供主动下载取消或下载总超时语义；
- 基础 `_LiteralJmOption` 不携带请求密码和登录插件，避免共享状态污染与凭据泄露；
- 业务数据写入必须原子化，下载缓存允许每日清理；
- 内容限制、下载额度、体积阈值和平台上传留在 handler 层，`JMService` 只负责返回可上传的已验证文件或失败；
- `{id}` 密码是轻量防探测措施，不等同于秘密或访问控制。

## 外部依赖风险

- `jmcomic` 的结构化 `construct()` 行为、`copy_option()` 嵌套插件共享语义与 `begin_manifest`/`finish_manifest` 生命周期是输出流程的关键兼容点；
- ZIP 输出仍显式关闭上游 `delete_original_file`，避免打包后删除其他请求可能复用的共享图片，图片由每日清理统一回收；
- PDF/ZIP 的实际加密兼容性由上游插件及 `pikepdf`、`pyzipper` 决定；
- OneBot 各实现（NapCat / LLOneBot / Lagrange / go-cqhttp）对群文件夹创建响应、私聊文件与大文件超时的行为存在差异；
- 在继承的 19 个适配器中，有 6 个（`bilibili_live`、`console`、`dodo`、`efchat`、`minecraft`、`wxmp`）无 `uniseg` `File` 导出器，无法使用文件下载发送；其他平台的文件大小、图片与撤回能力仍受协议端限制；
- 多进程部署无分布式锁或共享会话，当前设计面向单进程插件实例。

缓存协调决定见 [ADR-0002](../adr/0002-coordinate-cache-with-runtime-locks.md)。输出密码功能的最终范围、验证和后续事项见 [PLAN-0001](../plans/done/plan-0001-output-passwords.md)。
