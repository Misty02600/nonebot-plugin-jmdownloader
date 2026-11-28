<div align="center">
    <a href="https://v2.nonebot.dev/store">
    <img src="https://github.com/Misty02600/nonebot-plugin-template/releases/download/assets/NoneBotPlugin.png" width="310" alt="logo"></a>

## ✨ *基于 Nonebot2 的 JMComic 插件* ✨

[![LICENSE](https://img.shields.io/github/license/Misty02600/nonebot-plugin-jmdownloader.svg)](./LICENSE)
[![python](https://img.shields.io/badge/python-3.11+-blue.svg?logo=python&logoColor=white)](https://www.python.org)
[![Adapters](https://img.shields.io/badge/Adapters-Alconna-blue)](#适配器支持)
<br/>

[![uv](https://img.shields.io/badge/package%20manager-uv-black?logo=uv)](https://github.com/astral-sh/uv)
[![ruff](https://img.shields.io/badge/code%20style-ruff-black?logo=ruff)](https://github.com/astral-sh/ruff)

</div>

## 📖 介绍

JMComic 搜索、查询与下载插件，支持全局屏蔽 jm 号和 tag。全部 15 个命令均基于 `nonebot-plugin-alconna`（`on_alconna`）与通用消息（`uniseg`）构建，配合 `nonebot-plugin-uninfo` 与 `nonebot-plugin-waiter` 支持多平台运行；OneBot V11 保留群文件夹与私聊原生文件上传能力。

## 适配器支持

插件通过 `inherit_supported_adapters("nonebot_plugin_alconna", "nonebot_plugin_uninfo")` 继承 [Alconna](https://github.com/nonebot/plugin-alconna) 与 [Uninfo](https://github.com/RF-Tar-Railt/nonebot-plugin-uninfo) 共同支持的适配器（共 19 个），包括 OneBot V11、Telegram、Discord 等。宿主需要自行安装并配置对应适配器，运行时依赖不强制安装 OneBot。

| 能力 | OneBot V11 | Telegram、Discord 等平台 |
| --- | --- | --- |
| 查询、搜索与翻页 | 合并转发 | 支持合并转发时使用，否则逐条发送结果 |
| PDF/ZIP 下载 | 群文件或私聊文件原生上传 | 通过 Alconna `File` 发送，受平台文件类型、体积与权限限制 |
| 指定上传文件夹 | 支持（取决于协议端 API） | 不支持，命令会明确提示 |
| 群组/频道开关与黑名单 | 支持 | 通过 Uninfo 获取场景和成员权限（Telegram 额外提供 `get_chat_member` 权限回退） |
| 违规下载惩罚 | 普通成员加入黑名单，并尝试禁言 24 小时 | 普通成员加入当前场景黑名单，不调用 QQ 禁言 API |

> [!NOTE]
> **跨平台文件上传限制说明**：在继承的 19 个适配器中，有 **6 个适配器**（`bilibili_live`、`console`、`dodo`、`efchat`、`minecraft`、`wxmp`）在 Alconna `uniseg` 中不提供 `File` 导出器。在这些平台上执行 `jm下载` / `jm下载集` 时会明确提示「当前平台不支持文件发送，未扣除下载次数」，禁止降级为文本路径冒充成功，且不会扣除下载额度；其余查询、搜索与管理能力仍按适配器实际能力工作。

- 其他适配器的图片、文件和撤回能力以 Alconna 的[支持列表](https://github.com/nonebot/plugin-alconna#支持情况)为准；下载失败、文件超限、平台不支持文件发送或上传失败时均自动退回本次下载额度。搜索进度消息仅在支持撤回时尝试撤回，撤回失败不会影响结果。
- 群组/频道配置、用户下载额度按平台隔离；搜索翻页会话还按机器人与会话场景隔离。原有 OneBot V11 群号和用户 ID 数据继续沿用，无需迁移。
- 跨平台管理权限依赖 Uninfo（并在 Telegram 缺失成员角色时回退 `get_chat_member`），无法确认目标权限时按 fail-closed 取消黑名单操作；非超级管理员不能拉黑或解除拉黑超级管理员以及同级/更高级成员。无法识别角色的用户在违规下载时只会被阻止，不会自动加入黑名单。
- `jm启用群`、`jm禁用群` 的群标识属于发出命令的平台；OneBot V11 仅接受纯数字群号，其他平台负数群号可直接填写，频道或话题使用 `父场景ID/场景ID`。也可由超级用户在目标场景直接发送 `开启jm`。请按 NoneBot 的平台前缀规则配置 `SUPERUSERS`，避免不同平台的同号用户共享超级用户权限。
- `jm拉黑`、`jm解除拉黑` 接受用户提及（`@用户`）或用户 ID；在纯数字 ID 平台（OneBot、Discord、Telegram、Milky、Mirai）会严格校验 ASCII 数字 ID。Telegram 的普通 `@username` 不一定携带用户 ID，无法解析时请直接填写数字用户 ID；插件不会把用户名当作用户 ID 保存。

## 💿 安装

<details open>
<summary>使用 nb-cli 安装</summary>
在 NoneBot2 项目的根目录下打开命令行，输入以下指令即可安装

```bash
nb plugin install nonebot-plugin-jmdownloader --upgrade
```
使用 **pypi** 源安装

```bash
nb plugin install nonebot-plugin-jmdownloader --upgrade -i "https://pypi.org/simple"
```
使用**清华源**安装

```bash
nb plugin install nonebot-plugin-jmdownloader --upgrade -i "https://pypi.tuna.tsinghua.edu.cn/simple"
```
</details>

<details>

<summary>使用包管理器安装</summary>
在 NoneBot2 项目的插件目录下，打开命令行，根据你使用的包管理器，输入相应的安装命令

<details open>
<summary>uv</summary>

```bash
uv add nonebot-plugin-jmdownloader
```
安装仓库 main 分支

```bash
uv add git+https://github.com/Misty02600/nonebot-plugin-jmdownloader@main
```
</details>

<details>
<summary>pdm</summary>

```bash
pdm add nonebot-plugin-jmdownloader
```
安装仓库 main 分支

```bash
pdm add git+https://github.com/Misty02600/nonebot-plugin-jmdownloader@main
```
</details>

<details>
<summary>poetry</summary>

```bash
poetry add nonebot-plugin-jmdownloader
```
安装仓库 main 分支

```bash
poetry add git+https://github.com/Misty02600/nonebot-plugin-jmdownloader@main
```
</details>

打开 NoneBot2 项目根目录下的 `pyproject.toml` 文件，在 `[tool.nonebot]` 部分追加写入

```toml
plugins = ["nonebot_plugin_jmdownloader"]
```

</details>

## ⚙️ 配置

插件使用 [nonebot_plugin_localstore](https://github.com/nonebot/plugin-localstore) 分别存储持久化业务数据与可清理下载缓存。

在 NoneBot2 项目的 `.env` 文件中按需添加下表配置（所有配置均有默认值，零配置即可加载）：

|            配置项            | 必填 |  默认值   | 取值范围 / 说明 |
| :--------------------------: | :--: | :-------: | :---------------------------------------------------------------------- |
|       jmcomic_username       |  否  |    无     | JM 登录用户名（与密码同时配置时在启动后后台登录） |
|       jmcomic_password       |  否  |    无     | JM 登录密码（在配置对象的 `repr` 中隐藏） |
|       jmcomic_proxies        |  否  |  system   | 网络代理地址，禁止为空白或包含换行符/控制字符 |
|         jmcomic_log          |  否  |   False   | 是否开启 JMComic-Crawler-Python 的日志输出（ZIP 插件已强制关闭密码日志） |
|     jmcomic_thread_count     |  否  |    10     | 下载线程数量，有效范围 `1~64` |
|   jmcomic_group_list_mode    |  否  | blacklist | 群列表模式：`blacklist` / `whitelist`（忽略大小写） |
|     jmcomic_allow_groups     |  否  |    无     | 已废弃，请改用 `jmcomic_group_list_mode`；留空视为未设置 |
|    jmcomic_allow_private     |  否  |   True    | 是否允许私聊使用功能 |
|     jmcomic_user_limits      |  否  |     5     | 每位用户的每周下载限制次数，`>= 0`（`SUPERUSER` 豁免） |
|    jmcomic_output_format     |  否  |    pdf    | 输出格式：`pdf` 或 `zip`（忽略大小写） |
|     jmcomic_zip_password     |  否  |    无     | ZIP 密码模板，留空不加密，`{id}` 会按字面替换为 jm 号 |
|     jmcomic_pdf_password     |  否  |    无     | PDF 密码模板，留空不加密，`{id}` 会按字面替换为 jm 号 |
|   jmcomic_modify_real_md5    |  否  |   False   | 修改 PDF 的 MD5 以降低风控概率（仅 PDF 有效，上传后自动清理临时副本） |
|   jmcomic_results_per_page   |  否  |    20     | 每页显示的搜索结果数量，`> 0` |
|    jmcomic_max_page_count    |  否  |    150    | 单次下载最大页数限制，`>= 0`（`0` 不限制）；同时作用于单本与本子集，`SUPERUSER` 豁免 |
|   jmcomic_max_file_size_mb   |  否  |    100    | 单次发送最大文件体积（MB），`>= 0`（`0` 不限制）；超限退回额度，`SUPERUSER` 豁免 |
| jmcomic_allow_album_download |  否  |   False   | 是否允许使用本子集（多章节）下载功能 |
| jmcomic_punish_on_violation  |  否  |   True    | 群员在群聊/频道下载违规内容时是否惩罚（拉黑 + OneBot 尝试禁言 24 小时） |

**群列表模式说明：**
- `blacklist`（黑名单模式）：默认禁用所有群，只有显式启用的群才能使用。
- `whitelist`（白名单模式）：默认启用所有群，只有显式禁用的群不能使用。

**示例：**
```env
# 是否启用 JMComic 日志 (True 表示启用, False 表示禁用)
JMCOMIC_LOG=False
# JMComic 代理配置，更多格式参考 https://jmcomic.readthedocs.io/zh-cn/latest/option_file_syntax
JMCOMIC_PROXIES=127.0.0.1:10809
# 下载线程数量 (有效范围 1~64)
JMCOMIC_THREAD_COUNT=10
# JMComic 登录用户名与密码（不填则匿名访问，部分本子可能受限）
JMCOMIC_USERNAME=******
JMCOMIC_PASSWORD=******
# JMComic 群列表模式：blacklist（默认禁用）/ whitelist（默认启用）
JMCOMIC_GROUP_LIST_MODE=blacklist
# [废弃] 旧配置：True -> whitelist, False -> blacklist
# JMCOMIC_ALLOW_GROUPS=False
# JMComic 是否允许私聊使用功能
JMCOMIC_ALLOW_PRIVATE=True
# JMComic 每位用户的每周下载限制次数 (>= 0，SUPERUSER 豁免)
JMCOMIC_USER_LIMITS=5
# JMComic 输出格式：pdf 或 zip
JMCOMIC_OUTPUT_FORMAT=pdf
# JMComic ZIP 压缩包密码，仅 zip 格式有效，留空不加密，"{id}" 会替换为 jm 号
# JMCOMIC_ZIP_PASSWORD=your_password
# JMComic PDF 密码，仅 pdf 格式有效，留空不加密，"{id}" 会替换为 jm 号
# JMCOMIC_PDF_PASSWORD={id}
# JMComic 是否修改 PDF 文件的 MD5 值（仅 PDF 格式有效，上传后自动清理临时副本）
JMCOMIC_MODIFY_REAL_MD5=False
# 每页显示的搜索结果数量 (> 0)，建议 40 以内
JMCOMIC_RESULTS_PER_PAGE=20
# 单次下载最大页数限制 (>= 0，0 表示不限制；单本与本子集均生效，SUPERUSER 豁免)
JMCOMIC_MAX_PAGE_COUNT=150
# 单次发送最大文件体积，单位 MB (>= 0，0 表示不限制；SUPERUSER 豁免)
JMCOMIC_MAX_FILE_SIZE_MB=100
# 是否允许使用本子集（多章节）下载功能（默认关闭，每次下载消耗 1 次额度）
JMCOMIC_ALLOW_ALBUM_DOWNLOAD=False
# 群员下载违规内容时是否惩罚（群黑名单 + OneBot 尝试禁言 24 小时）
JMCOMIC_PUNISH_ON_VIOLATION=True
```

> [!WARNING]
> **`.env` 密码/字符串字面量转义提示**：NoneBot2 读取 `.env` 时会先对未知字段执行 JSON 解析，因此未加额外引号的 `true`、`false`、`1e5`、`null` 等会被预解析为 `bool`、`float` 或 `None`（与原文本不一致，例如 `null` 会变成空值）。如果 `JMCOMIC_USERNAME`、`JMCOMIC_PASSWORD`、`JMCOMIC_ZIP_PASSWORD` 或 `JMCOMIC_PDF_PASSWORD` 的值恰好像这类 JSON 字面量，请在 `.env` 中使用 JSON 字符串引号包裹，例如：
> ```env
> JMCOMIC_PASSWORD='"true"'
> JMCOMIC_PDF_PASSWORD='"1e5"'
> JMCOMIC_ZIP_PASSWORD='"null"'
> ```

> [!IMPORTANT]
> `JMCOMIC_ALLOW_GROUPS` 配置项已废弃，使用时会输出废弃告警并自动映射：
> - `JMCOMIC_ALLOW_GROUPS=True` → `JMCOMIC_GROUP_LIST_MODE=whitelist`
> - `JMCOMIC_ALLOW_GROUPS=False` → `JMCOMIC_GROUP_LIST_MODE=blacklist`
>
> 若同时显式配置了 `JMCOMIC_GROUP_LIST_MODE` 与 `JMCOMIC_ALLOW_GROUPS`，**以显式配置的 `JMCOMIC_GROUP_LIST_MODE` 为准**。

> [!IMPORTANT]
> `JMCOMIC_BLOCKED_MESSAGE` 配置项已在新版本中移除，现在会读取机器人的 `nickname` 发送屏蔽本子的代替消息。

## 🎉 使用

### 指令表

全部 15 个命令均基于 `on_alconna` 注册，支持 `COMMAND_START` 前缀与常见大小写变体，并自动兼容 Discord `<@bot> /jm下载 123456`、OneBot `@bot /jm下载 123456` 以及 Telegram `/jm下载@bot_username 123456` 触发格式。

| 指令 | 别名示例 | 权限 | 需要@ | 范围 | 说明 |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `jm下载 [id]` | `JM下载` / `Jm下载` / `jM下载` | 群员 | 否 | 群聊/私聊 | 下载指定 jm 号的单本到群文件或私聊 |
| `jm下载集 [id] [章节]` | `JM下载集` / `Jm下载集` / `jM下载集` | 群员 | 否 | 群聊/私聊 | 下载本子集，可选章节如 `1-5` 或 `1,3,5`（需开启 `JMCOMIC_ALLOW_ALBUM_DOWNLOAD`） |
| `jm查询 [id]` | `JM查询` / `Jm查询` / `jM查询` | 群员 | 否 | 群聊/私聊 | 查询指定 jm 号的本子详情与所属本子集信息 |
| `jm搜索 [关键词]` | `JM搜索` / `Jm搜索` / `jM搜索` | 群员 | 否 | 群聊/私聊 | 搜索 JMComic 漫画并返回分页列表 |
| `jm下一页` | `JM下一页` / `Jm下一页` / `jM下一页` | 群员 | 否 | 群聊/私聊 | 查看当前搜索会话的下一页结果 |
| `jm设置文件夹 [文件夹名]` | `JM设置文件夹` / `Jm设置文件夹` | 管理员 | 否 | 群聊（仅 OneBot V11） | 设置群聊内本子的上传文件夹（仅支持 OneBot V11 群文件） |
| `jm拉黑 [@用户\|用户ID]` | `JM拉黑` / `Jm拉黑` / `jM拉黑` | 管理员 | 否 | 群聊 | 将指定用户加入当前群/频道黑名单 |
| `jm解除拉黑 [@用户\|用户ID]` | `JM解除拉黑` / `jm移除拉黑` / `jm取消拉黑` 等 | 管理员 | 否 | 群聊 | 将指定用户移出当前群/频道黑名单 |
| `jm黑名单` | `JM黑名单` / `Jm黑名单` / `jM黑名单` | 管理员 | 否 | 群聊 | 以纯文本排序列出当前群/频道黑名单中的用户 ID（不触发群发 `@`） |
| `jm启用群 [群标识...]` | `JM启用群` / `jm开启群` / `JM开启群` 等 | 超级用户 | 否 | 群聊/私聊 | 批量启用指定群/场景的插件功能，空格分隔多个标识 |
| `jm禁用群 [群标识...]` | `JM禁用群` / `jm关闭群` / `JM关闭群` 等 | 超级用户 | 否 | 群聊/私聊 | 批量禁用指定群/场景的插件功能，空格分隔多个标识 |
| `开启jm` | `开启JM` / `开启Jm` / `开启jM` | 超级用户 | 否 | 群聊 | 启用当前群/频道的插件功能 |
| `关闭jm` | `关闭JM` / `关闭Jm` / `关闭jM` | 管理员 | 否 | 群聊 | 禁用当前群/频道的插件功能；管理员/群主**只能关不能开**，需 60 秒内二次确认 |
| `jm禁用id [id...]` | `JM禁用id` / `jm禁用ID` / `JM禁用ID` 等 | 超级用户 | 否 | 群聊/私聊 | 添加全局禁止下载/查询/搜索的 jm 号，空格分隔多个数字 ID |
| `jm禁用tag [tag...]` | `JM禁用tag` / `jm禁用TAG` / `JM禁用TAG` 等 | 超级用户 | 否 | 群聊/私聊 | 添加全局禁止的标签（匹配忽略大小写），空格分隔多个 tag |

### 功能规则说明

- **命令前缀与平台触发**：命令受 NoneBot `COMMAND_START` 配置控制；在 Discord 中可使用 `<@bot> /jm下载 123456`（OneBot 中支持 `@bot /jm下载 123456`），在 Telegram 中支持 `/jm下载@bot_username 123456`（仅剥离指向当前机器人的后缀）。
- **`关闭jm` 二次确认**：触发后需由**原发起者在原群组/频道场景内于 60 秒内**发送 `确认` 方可关闭；回复其他内容、非原场景回复或超时均自动取消，且无法跨群/跨私聊确认。
- **全局内容限制（`jm禁用id` / `jm禁用tag`）**：
  - 在**私聊和群聊/频道均强制生效**；私聊中触发限制会直接拒绝，不执行群惩罚。
  - 同时覆盖 `jm下载`、`jm下载集`、`jm查询` 与 `jm搜索`（含翻页）：搜索中受限本子不会下载封面并替换为屏蔽提示，查询直接拒绝（不施加群惩罚），下载与本子集下载直接阻止。
  - 支持 **album 与章节 ID 双向校验**（单本同时核对 `photo.id` 与所属 `album_id`，本子集同时核对 `album.id` 与全部所选章节的 `photo_id`），且 tag 匹配忽略大小写。
  - 仅在群组/频道触发下载违规时，默认对可识别角色的普通成员执行惩罚（加入当前场景黑名单；OneBot V11 额外尝试禁言 24 小时，可通过 `JMCOMIC_PUNISH_ON_VIOLATION` 关闭）。**超管、群管理员、群主与角色未知用户均不会被惩罚。**
- **群黑名单覆盖范围**：被拉黑的普通用户在当前群/频道内将被拦截 `jm下载`、`jm下载集`、`jm查询`、`jm搜索` 与 `jm下一页` 全部五个核心功能（`SUPERUSER` 不受群黑名单影响）。
- **页数、文件体积与额度限制**：
  - `JMCOMIC_MAX_PAGE_COUNT` 同时作用于单本下载与本子集下载（按所选章节总页数计算），`0` 表示不限制。
  - `JMCOMIC_MAX_FILE_SIZE_MB` 在上传前校验产物大小（默认 `100` MB，`0` 表示不限制），超限时拒绝发送并退回额度。
  - 同一用户的下载请求按用户粒度串行执行，并采用原子预扣与失败自动退额机制；`SUPERUSER` 豁免下载次数、单次页数与单次文件体积限制。
- **群文件夹与定时任务**：
  - `jm设置文件夹` 仅支持 OneBot V11 群文件且依赖协议端 API，机器人会先查找同名文件夹，不存在时尝试创建。
  - 每周一 00:00 自动重置已记录用户的每周下载次数；每天 03:00 在等待进行中的下载与上传结束后清理缓存目录。

### 🎨 效果图
![search](img/search.png)
![query](img/query.png)
![download](img/download.png)

## 📃 许可证

本项目采用 [MIT](./LICENSE) 许可证。

## 🙏 致谢

[JMComic-Crawler-Python](https://github.com/hect0x7/JMComic-Crawler-Python)提供的API
