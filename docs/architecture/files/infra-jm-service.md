# 下载实现与维护要点

下载服务决定产物名称和请求密码，随后请共享缓存复用已有文件或交给 JM 客户端下载。聊天接入层在准备前取得读锁，持有到上传返回。定时任务在所有读锁释放后独占清理，SDK 配置和文件验证各由基础设施模块负责。

- [下载服务](../../../src/nonebot_plugin_jmdownloader/services/download.py) 处理章节选择、缓存路径和可选 PDF 副本。
- [JM 客户端](../../../src/nonebot_plugin_jmdownloader/infra/jm_client.py) 调用 SDK 处理详情、搜索和下载，并通过 HTTP 获取封面。
- [运行时装配](../../../src/nonebot_plugin_jmdownloader/bot/runtime.py) 让命令和定时任务共享同一个文件缓存。

## 必须保持的不变量

### 请求密码不能写入基础 option

`_photo_option` 和 `_album_option` 是共享对象。请求密码只能进入 `copy_option_with_password()` 返回的 option。当前 jmcomic `copy_option()` 会共享嵌套的 `plugins.src_dict`，所以 [`jm_option.py`](../../../src/nonebot_plugin_jmdownloader/infra/jm_option.py) 中的显式深拷贝不能省略。

### photo 与 album 的差异集中处理

- photo 使用 `after_photo`，输出名为 `photo.id`；
- album 使用 `after_album`，基础名为 `album_<album.id>`；
- 部分章节只改变 album 副本及输出名，密码仍使用 `album.id`；
- ZIP 保留源图片，避免内容重叠请求相互删除。

新增输出模式时，先扩展 `OutputFormat`、jmcomic 插件块和真实文件验证器，再接入共享缓存流程。

### 缓存租约跨越服务返回边界

`OutputCache.prepare()` 的同路径锁只覆盖文件准备，无法保护已经返回给 OneBot 的路径。因此生产 handler 必须在调用 `prepare_*_file()` 前取得 `OutputCache.usage()`，并持有到上传 API 返回。定时清理只能调用 `OutputCache.clear()` 获取写锁，不能直接删除目录。

### 返回路径必须经过实际验证

缓存复用和新下载都使用当前密码实际打开 PDF/ZIP。密码或加密开关改变会自然导致旧文件验证失败并重建，不需要 sidecar。开启 MD5 修改时，新副本也必须再次验证。

## 修改时要注意什么

| 想修改 | 至少检查 |
|---|---|
| 登录、代理、线程或缓存目录 | `JMOptionContext`、`create_jm_option()`、依赖组装和 README |
| PDF/ZIP 插件参数 | `jm_option.py`、真实文件验证和上游 jmcomic 版本 |
| 密码模板 | `resolve_output_password()`、`output_password.py`、配置模型和 README |
| album 章节输出名 | `build_album_output_name()`、上传显示名和缓存碰撞测试 |
| 缓存复用或并发 | `output_cache.py`、下载 handler、两个 runtime flow |
| 下载超时或主动取消 | `asyncio.to_thread()`、两层锁和 [ADR-0002](../../adr/0002-coordinate-cache-with-runtime-locks.md)；必须重新定义取消语义 |
| PDF MD5 | 两个 prepare 方法和加密/未加密组合测试 |
| jmcomic 版本 | `copy_option()` 嵌套复制、插件 hook/kwargs 和 client 行为 |

## 测试入口

- [test_download.py](../../../tests/test_download.py) 验证下载编排、请求密码隔离、章节命名和 MD5 副本。
- [test_output_cache.py](../../../tests/test_output_cache.py) 验证文件校验、并发租约和清理。
- [test_handlers.py](../../../tests/test_handlers.py) 验证四条下载路径的上传租约。

完整状态顺序见 [输出准备与密码流程](../flows/output-preparation.md)，缓存所有权见 [缓存使用与清理流程](../flows/cache-lifecycle.md)。
