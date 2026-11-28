# `infra/jm_service.py` 文件导读

源码：[`src/nonebot_plugin_jmdownloader/infra/jm_service.py`](../../../src/nonebot_plugin_jmdownloader/infra/jm_service.py)

## 看完先记住

`JMService` 是 handler 面向 JM 能力的异步门面。它负责把严格校验后的对象 ID、安全输出路径、请求密码、线程安全 `jmcomic` client/downloader、章节级并发锁、PDF MD5 后处理与封面下载连接起来；结构化 option 构造、缓存并发、文件验证、封面模糊与 PDF 流式处理已分别下沉到专门模块，不应重新堆回服务类。

## 关键区域

| 区域或符号 | 作用 | 为什么重要 |
|---|---|---|
| `_validate_numeric_id()` | 严格校验非空 ASCII 数字 ID | 防止路径穿越、非法文件名与 URL 注入 |
| `_resolve_httpx_proxy()` | 将 `JMOptionContext.proxies` 映射为 `httpx` `(proxy, trust_env)` | 让封面下载复用并遵守插件代理配置 |
| `build_album_output_name()` | 对去重排序后的章节索引生成稳定输出名 | 同时决定缓存键、上传文件名与碰撞安全 |
| `_extract_album_photo_ids()` | 提取本子集所选章节的全部 `photo_id` | 为 `OutputCache.lock_photos()` 提供章节锁集合 |
| `JMService.__init__()` | 创建 photo/album 基础 `_LiteralJmOption`、`_client_lock` 与共享 `OutputCache` | 服务级对象不能携带请求密码或触发导入期登录 |
| `warmup()`、`login_if_configured()` | 在工作线程预热双 client；配置账号密码时异步登录并同步 cookies | 避免导入期阻塞与登录状态丢失，确保 photo/album 双 client 共享 cookies |
| `_get_client()`、`_get_http_client()`、`aclose()` | 在 `_client_lock` 保护下获取 JM client；懒建并复用共享 `httpx.AsyncClient`，停机释放 | 杜绝事件循环阻塞与并发建连竞态，避免连接池泄漏 |
| `cache_usage()`、`clear_cache()`、`cleanup_ephemeral_output()` | 暴露缓存共享租约、独占清理（含清空 `getindex` 缓存）及上传后临时 MD5 PDF 回收 | 租约覆盖准备到上传与清理全区间，且绝不误删标准缓存 |
| `_resolve_password()`、`_create_request_downloader()` | 按输出格式解析密码，在 `_client_lock` 下创建 downloader 并切换深拷贝请求 option | 避免并发请求污染基础 option 与插件树 |
| `download_photo()`、`download_album()` | 在工作线程中通过 `begin_manifest`/`finish_manifest` + `raise_if_has_exception()` 下载 | 适配 `jmcomic>=2.7.10` 清单机制，杜绝残缺下载污染缓存 |
| `_prepare_output()`、`prepare_photo_file()`、`prepare_album_file()` | 校验缓存目录包含边界，委托 `OutputCache.prepare` / `prepare_and_apply`（带 `photo_ids`） | 仅返回经完整验证且必要时完成锁内流式 MD5 复制的文件 |
| `get_photo()`、`get_album()`、`get_album_from_photo()`、`search()` | 将 `_get_client()` 与同步 JM API 全部包进 `asyncio.to_thread` | 保证主事件循环零同步网络/初始化阻塞 |
| `download_avatar()` | 复用共享代理 `httpx.AsyncClient` 流式下载封面（15s 超时、5 MiB 上限、`Content-Type: image/*`） | 拒绝 WAF/HTML 响应与超大响应，配合 `image_utils.py` 处理 |
| `format_photo_info()`、`format_album_info()` | 格式化展示文本（直接使用 1-based `album_index`） | 统一查询、搜索与下载进度的展示语义 |

## 它和其他文件怎么配合

```text
bot/dependencies.py（懒加载工厂 + startup 预热/登录 + shutdown aclose()）
  └─ 构造 JMOptionContext 和共享 JMService
       ├─ jm_option.py：_LiteralJmOption.construct 基础 option 与请求密码深拷贝
       ├─ output_cache.py：读写锁、路径包含校验、输出路径锁、lock_photos 章节锁与 prepare_and_apply
       ├─ output_password.py：模板解析、无告警 PDF 验证与全条目 ZIP 验证（512 MiB 上限）
       ├─ pdf_utils.py：流式唯一 MD5 PDF 与 is_ephemeral_md5_pdf_path 识别
       ├─ image_utils.py：封面安全缩略、RGB 转换、模糊与 ImageProcessingError（供 search/query 调用）
       ├─ bot/handlers/download.py：单用户锁 + 原子预扣 + cache_usage + jmcomic_max_file_size_mb + 上传 + cleanup_ephemeral_output
       └─ bot/handlers/scheduled.py：通过独占入口 clear_cache() 定时清理缓存
```

`JMService` 不导入 NoneBot event、matcher、permission、OneBot bot 或 `DataManager`。这些职责留在 `bot/`，使下载与缓存编排可独立单元测试。

## 必须保持的不变量

### 结构化 Option 与请求密码隔离

`_photo_option` 和 `_album_option` 是共享对象，由 `_LiteralJmOption.construct()` 构造，禁用 `${ENV}` 展开、不挂 `after_init` 登录插件且对 ZIP 插件设置 `log: False`。请求密码只能写入 `copy_option_with_password()` 返回的副本；由于上游 `copy_option()` 仍会共享嵌套 `plugins.src_dict`，[`jm_option.py`](../../../src/nonebot_plugin_jmdownloader/infra/jm_option.py) 中的显式深拷贝不可省略。

### 客户端线程安全与事件循环非阻塞

`_get_client()` 和 `JmDownloader(base_option)` 必须在 `_client_lock`（`threading.Lock`）保护下执行，且所有业务方法都必须把 `_get_client()` 放进 `asyncio.to_thread()` 回调内部解析，禁止在事件循环线程直接构建客户端。

### 完整下载清单与路径包含边界

- `download_photo()` 与 `download_album()` 必须包裹 `dler.begin_manifest(detail)` / `try ... finally: dler.finish_manifest(detail)` 并调用 `dler.raise_if_has_exception()`；
- 所有 `photo_id` / `album_id` 必须通过 `_validate_numeric_id()`（严格 ASCII 数字），输出路径必须经 `_build_safe_output_path()` 与 `OutputCache._ensure_inside_output_dir()` 双重确认严格位于缓存根目录内部。

### photo 与 album 并发和差异集中处理

- photo 使用 `after_photo`，输出名为 `photo.id`，章节锁为 `[photo.id]`；
- album 使用 `after_album`，基础名为 `album_<album.id>`，部分章节按去重排序索引生成稳定后缀，章节锁为全部所选章节的 `photo_id`（`OutputCache.lock_photos()` 按字典序加锁防死锁），密码仍使用 `album.id`；
- ZIP 保持 `delete_original_file: false`，避免重叠请求相互删除共享图片。

### 缓存租约与临时 MD5 副本回收

`OutputCache.prepare()` 的路径锁只覆盖文件准备，无法保护返回给上传流程后的文件。生产 handler 必须在调用 `prepare_*_file()` 前持有 `cache_usage()`，覆盖体积校验、平台上传，并在 `finally:` 调用 `cleanup_ephemeral_output(file_path)` 立即删除临时 `_md5_<8hex>.pdf` 副本后再释放读锁。`cleanup_ephemeral_output()` 严格校验 `modify_md5`、PDF 格式、缓存目录包含关系与临时后缀正则，绝不删除标准缓存文件。

### 返回路径与封面均经过严格校验

- 缓存复用、新下载与 MD5 副本均以当前密码实际打开验证；ZIP 校验覆盖全部非目录条目及加密位一致性，并限制总读取不超过 512 MiB。
- `download_avatar()` 拒绝非 `image/*` 响应与超 5 MiB 响应；上层 `search.py`/`query.py` 调用 `blur_image_async()` 时需捕获 `(AvatarDownloadError, ImageProcessingError, ValueError)`，避免单张坏图或解压炸弹中断整页结果。

## 修改时要注意什么

| 想修改 | 至少检查 |
|---|---|
| 登录、代理、线程或缓存目录 | `JMOptionContext`、`create_jm_option()`、`_resolve_httpx_proxy()`、`login_if_configured()`、依赖组装和 README |
| PDF/ZIP 插件参数 | `jm_option.py`（`_LiteralJmOption`、`log: False`）、真实文件验证和上游 `jmcomic` 版本 |
| 密码模板 | `_resolve_password()`、`output_password.py`、配置模型和 README |
| album 章节输出名 | `build_album_output_name()`、`_extract_album_photo_ids()`、上传显示名和缓存碰撞测试 |
| 缓存复用、路径安全或并发 | `output_cache.py`（`lock_photos`、`prepare_and_apply`）、下载 handler、两个 runtime flow |
| 文件体积阈值或下载配额 | `config.py`（`jmcomic_max_file_size_mb`）、`bot/handlers/download.py` 与 README |
| 下载超时或主动取消 | `asyncio.to_thread()`、多层锁和 [ADR-0002](../../adr/0002-coordinate-cache-with-runtime-locks.md)；必须重新定义取消语义 |
| PDF MD5 与临时副本清理 | `pdf_utils.py`、`_prepare_output()`、`cleanup_ephemeral_output()` 和加密/未加密组合测试 |
| 封面抓取与模糊 | `download_avatar()`、`aclose()`、`image_utils.py`（`ImageProcessingError`）和 `search.py`/`query.py` |
| `jmcomic` 版本 | `_LiteralJmOption.construct()`、`copy_option()` 嵌套复制、`begin_manifest`/`raise_if_has_exception` 与 `getindex` 缓存 |

## 测试入口

- [`test_jm_service.py`](../../../tests/units/test_jm_service.py)：服务编排、清单异常、登录同步、代理封面、缓存失效、`lock_photos`、MD5 副本与回收；
- [`test_jm_option.py`](../../../tests/units/test_jm_option.py)：`_LiteralJmOption.construct`、`${ENV}` 防注入、ZIP `log: False` 与深拷贝隔离；
- [`test_output_cache.py`](../../../tests/units/test_output_cache.py)：读写锁、路径包含校验、`lock_photos` 与逐项清理；
- [`test_output_password.py`](../../../tests/units/test_output_password.py)：模板、无告警 PDF 验证与全条目/512 MiB 上限 ZIP 验证；
- [`test_pdf_utils.py`](../../../tests/units/test_pdf_utils.py) 与 [`test_image_utils.py`](../../../tests/units/test_image_utils.py)：流式 MD5 副本、尾部 `%%EOF`、像素上限与 `ImageProcessingError`；
- [`test_cross_platform.py`](../../../tests/bot/test_cross_platform.py) 与 [`test_security_p0.py`](../../../tests/bot/test_security_p0.py)：跨平台准备到上传租约、并发额度、页数与体积限制；
- [`test_config.py`](../../../tests/units/test_config.py)：配置默认值与校验边界。

完整状态顺序见 [输出准备与密码流程](../flows/output-preparation.md)，缓存所有权见 [缓存使用与清理流程](../flows/cache-lifecycle.md)。
