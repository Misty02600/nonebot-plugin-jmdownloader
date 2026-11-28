# 缓存使用与清理流程

## 这条流程保证什么

在单个 Bot 进程内，定时清理不会删除正在下载、验证、体积检查、上传或临时副本清理中的文件；同时并发下载同一最终文件或共享同一章节图片目录（`Bd_Pid`）的请求不会相互破坏缓存。该流程只协调可丢弃的插件缓存目录，不涉及 `data_dir` 中的持久业务数据。

正式取舍见 [ADR-0002](../../adr/0002-coordinate-cache-with-runtime-locks.md)，核心实现位于 [`OutputCache`](../../../src/nonebot_plugin_jmdownloader/infra/output_cache.py)，对 handler 的入口由 [`JMService`](../../../src/nonebot_plugin_jmdownloader/infra/jm_service.py) 暴露。

## 参与者和锁层次

| 参与者 | 所有权 / 锁 | 保护区间 |
|---|---|---|
| 下载流水线 `_run_download_pipeline` | 单用户下载互斥锁 `get_user_download_lock(uid_key)` | 同一用户的原子预扣、准备、体积校验、上传、临时副本清理与失败退额 |
| 单本与本子集下载 handler | `aiorwlock` 读锁（`JMService.cache_usage()`） | 调用 `prepare_*_file()` 前，经体积校验与 `send_file()`，直至 `cleanup_ephemeral_output()` 结束 |
| `OutputCache.prepare()` / `prepare_and_apply()` | 最终输出路径锁（按 `Path.resolve()` 索引） | 路径边界校验、缓存验证、失效删除、下载、新输出验证及可选 MD5 源副本生成 |
| `OutputCache.lock_photos()` | 章节级图片目录锁（按排序后的 `photo_id` 依次获取） | 缓存未命中执行 `jmcomic` 下载期间对共享 `Bd_Pid` 图片目录的写入 |
| 定时清理（`jmdownloader_clear_cache_dir`） | `aiorwlock` 写锁（`JMService.clear_cache()`） | 独占清理缓存目录下全部子文件、符号链接与子目录，并清空实体 LRU 缓存 |

固定锁顺序是：

```text
单用户下载锁 → 缓存读锁 (cache_usage) → 最终输出路径锁 (_output_locks) → 章节级图片目录锁 (lock_photos，按 photo_id 排序)
```

清理只获取缓存写锁。不要反向获取，也不要在持有读锁时升级为写锁。每条下载调用链只在最外层获取一次缓存读锁，使租约清晰覆盖文件准备、体积检查、平台上传与临时 MD5 副本清理。`OutputCache` 在操作任意路径前都会调用 `_ensure_inside_output_dir()` 校验 `path.resolve().is_relative_to(output_dir.resolve())` 且非根目录本身，越界路径立即抛出 `ValueError`。

## 正常下载与上传

```text
handler 获取单用户下载锁
  ├─ 原子预扣用户额度（SUPERUSER 跳过）
  ├─ 请求缓存读锁（JMService.cache_usage()）
  │    ├─ 多个不同用户的请求可以并行进入
  │    ├─ OutputCache 校验路径边界并获取最终输出路径锁
  │    │    ├─ 用当前密码实际验证现有输出
  │    │    │    └─ 有效：直接复用
  │    │    └─ 无效：删除旧输出
  │    │         ├─ 获取排序后的 lock_photos(photo_ids)
  │    │         ├─ 执行 jmcomic 清单化下载并 raise_if_has_exception()
  │    │         └─ 实际验证新输出（失败立即丢弃）
  │    ├─ 若 PDF 且开启 modify_md5（prepare_and_apply 仍在路径锁内）
  │    │    └─ 流式生成并复验 _md5_<8hex>.pdf 临时副本
  │    ├─ 校验文件体积上限（jmcomic_max_file_size_mb，SUPERUSER 豁免）
  │    ├─ 平台上传在读锁范围内读取该路径
  │    └─ finally: 调用 jm.cleanup_ephemeral_output(file_path) 立即清理临时 MD5 副本
  ├─ 释放缓存读锁
  └─ finally: 上传未成功时自动调用 dm.refund_user_limit() 退回预扣额度
```

- 最终输出路径锁按规范化路径去重相同目标文件；不同输出路径可以并行准备。等待者进入锁后会重新验证缓存，通常直接复用前一个请求刚生成的文件。
- `lock_photos(photo_ids)` 通过 `AsyncExitStack` 按字典序对去重后的 `photo_id` 依次加锁，避免单本下载与包含同一章节的本子集下载（或两个重叠章节集合的本子集下载）并发写同一 `Bd_Pid` 图片目录，同时按固定排序加锁消除多章节交叉死锁风险。
- 路径锁表和章节锁表均记录引用计数，最后一个使用者退出后立即从字典删除条目，避免内存长期增长。

## 定时清理

每天 03:00，[`scheduled.py`](../../../src/nonebot_plugin_jmdownloader/bot/handlers/scheduled.py) 注册的命名空间定时任务 `jmdownloader_clear_cache_dir`（配置 `replace_existing=True`、`misfire_grace_time=3600`、`coalesce=True`、`max_instances=1`）动态获取共享 `JMService` 并调用 `clear_cache()`：

1. 请求缓存写锁（`self._cache_lock.writer_lock`）；
2. 等待已有下载、上传与临时副本清理释放读锁；
3. 写锁等待期间阻止新读者持续插队；
4. 在 `asyncio.to_thread()` 中执行 `_clear_sync()`：保留缓存根目录本身，遍历其下一级条目，跳过目录外条目，逐项删除文件、符号链接（不跟随链接目标）并自底向上清理子目录；单个条目因 Windows 文件句柄占用等抛出 `OSError` 时仅记录异常日志，不中断其余条目的清理；
5. 清理完成后清空 `JmAlbumDetail.getindex` 与 `JmPhotoDetail.getindex` 的 LRU 缓存；
6. 释放写锁，等待中的普通请求继续进入并按需重建输出。

当前策略是“等待后清理”，不是“发现忙碌就跳过”。若未来改变清理策略，应创建新的 ADR，而不是依赖 `aiorwlock` 的内部等待队列。

## 线程与取消边界

同步的 `jmcomic` 下载、文件验证、流式 MD5 复制与目录清理通过标准 `asyncio.to_thread()` 离开事件循环。项目不额外实现“任务取消后等待线程结束”的包装：

- 当前源码没有主动下载超时或主动 `Task.cancel()`；
- NoneBot 2.5+ 在屏蔽取消作用域中运行 Matcher，正常停机不会在下载中途取消 handler；
- APScheduler 只会在调度器停机时取消定时任务，此时不会再接受新的下载；
- 强制结束进程或断电会直接终止线程，自定义协程包装同样无法保证缓存完整；下次准备时实际文件验证会自动淘汰不完整缓存并重建。

如果未来加入下载超时、主动取消或新的后台任务所有权，必须重新设计线程取消与锁释放语义，并补充对应 ADR 和测试；不能默认认为 `asyncio.to_thread()` 会停止已经运行的线程。

## 范围与维护提示

- 所有锁都是进程内锁；多个 Bot 进程共享同一缓存目录不受保护，当前明确不支持这种部署。
- 新增任何“准备文件后由外部消费者读取”的入口，都必须像现有 handler 一样持有 `cache_usage()` 到消费及临时副本清理完成。
- 不要在定时 handler 中绕过 `JMService.clear_cache()` 直接删除缓存目录。
- 虽然 `lock_photos()` 已串行化并发写入同一 `Bd_Pid` 目录的下载，ZIP 插件仍必须保持 `delete_original_file: false`，避免一个请求打包后删除其他请求仍可能复用的源图片，统一由每日清理回收。
- 覆盖测试位于 [`test_cross_platform.py`](../../../tests/bot/test_cross_platform.py)、[`test_security_p0.py`](../../../tests/bot/test_security_p0.py)、[`test_output_cache.py`](../../../tests/units/test_output_cache.py) 和 [`test_jm_service.py`](../../../tests/units/test_jm_service.py)。
