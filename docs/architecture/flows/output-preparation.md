# 输出准备与密码流程

## 目的

`prepare_photo_file()` 和 `prepare_album_file()` 只返回严格位于缓存目录内、真实存在、下载完整、加密状态符合当前配置且能用当前密码实际打开验证的 PDF 或 ZIP。配置改变时不扫描历史缓存，而是在目标文件下一次准备发送时验证并按需重建。

入口位于 [`JMService`](../../../src/nonebot_plugin_jmdownloader/infra/jm_service.py)，结构化 option 构造位于 [`jm_option.py`](../../../src/nonebot_plugin_jmdownloader/infra/jm_option.py)，缓存编排位于 [`OutputCache`](../../../src/nonebot_plugin_jmdownloader/infra/output_cache.py)，密码解析与格式验证位于 [`output_password.py`](../../../src/nonebot_plugin_jmdownloader/infra/output_password.py)，流式 MD5 副本生成位于 [`pdf_utils.py`](../../../src/nonebot_plugin_jmdownloader/infra/pdf_utils.py)。

## 参与者

| 参与者 | 职责 |
|---|---|
| 下载 handler | 单用户互斥锁、原子预扣额度、持有缓存共享租约、调用准备方法、执行 `jmcomic_max_file_size_mb` 体积检查、上传并在 `finally:` 清理临时 MD5 副本、失败退额 |
| `JMService` | ASCII 数字 ID 与输出路径包含校验、解析请求密码、提取章节 `photo_ids`、构造清单化请求 downloader、触发可选 PDF 后处理与提供 `cleanup_ephemeral_output()` |
| `jm_option.py` | 通过 `_LiteralJmOption.construct` 与 `_LiteralDirRule` 构造禁用 `${ENV}` 展开的基础 option（无导入期登录、ZIP `log: False`），并深拷贝插件树注入请求密码 |
| `OutputCache` | 路径包含校验、串行化同路径准备、通过 `lock_photos` 隔离重叠 `Bd_Pid` 写入、决定复用或重建、清理无效输出，并通过 `prepare_and_apply` 保护 MD5 源读取 |
| jmcomic 输出插件 | 在活动下载清单（manifest）内收集图片并生成 PDF/ZIP；存在 `encrypt.password` 时执行加密 |
| `output_password.py` | 字面替换 `{id}`，实际打开并完整验证 PDF/ZIP 的密码、加密位一致性与大小安全边界 |
| `pdf_utils.py` | 以 64 KiB 分块流式复制源 PDF，在末尾 `%%EOF` 前追加纯 ASCII 十六进制随机注释并独占创建临时副本 |

## 主流程

```text
handler 获取单用户下载锁并原子预扣额度（SUPERUSER 跳过预扣）
  └─ 取得缓存共享租约（cache_usage）
       ├─ JMService 校验 ASCII 数字 ID、路径包含边界，解析当前密码与章节 photo_ids
       ├─ OutputCache 获取最终输出路径锁（prepare 或 prepare_and_apply）
       │    ├─ 用当前密码实际验证现有输出
       │    │    └─ 成功：直接复用
       │    └─ 验证失败：删除旧输出
       │         ├─ 获取排序后的 lock_photos(photo_ids)
       │         ├─ 复制基础 _LiteralJmOption 并深拷贝 plugins.src_dict
       │         ├─ 设置或移除本次 encrypt.password（ZIP 保持 log: False）
       │         ├─ 在 with downloader as dler: 内调用 begin_manifest -> download -> finish_manifest -> raise_if_has_exception()
       │         └─ 实际验证新 PDF/ZIP（任意失败立即删除残片）
       │
       ├─ PDF 且启用 modify_md5？（仍在输出路径锁内 via prepare_and_apply）
       │    ├─ 流式生成唯一 _md5_<8hex>.pdf 临时副本（O_EXCL）
       │    ├─ 再次用同一密码规则验证副本
       │    └─ 返回临时副本路径
       │
       ├─ 校验文件体积上限（jmcomic_max_file_size_mb，SUPERUSER 豁免）
       ├─ send_file 根据平台发送真实文件（OneBot 保留原生上传）
       └─ finally: jm.cleanup_ephemeral_output(file_path) 立即回收临时 MD5 副本
  └─ 释放缓存共享租约；若上传未成功则自动退回预扣额度
```

## 密码解析

当前输出格式只读取自己的配置：PDF 使用 `jmcomic_pdf_password`，ZIP 使用 `jmcomic_zip_password`。

- `None` 或空字符串：不加密；
- 固定字符串：直接作为密码；
- 包含 `{id}`：把所有字面 `{id}` 替换为当前对象 ID；
- 其他花括号保持原样，不使用 Python `format()`。

单本使用 `photo.id`。本子集无论下载全部还是选择部分章节，都使用 `album.id`；章节选择只改变内容和输出文件名（章节索引先去重并排序，超长时按排序后的索引计算 8 位短哈希 `sel_<8hex>`）。

## 结构化 Option、共享状态与完整清单下载

`jm_option.py` 不再拼接 YAML 字符串，而是通过 `_LiteralJmOption.construct(option_dict)`（配合 `_LiteralDirRule` 与 `version=JmModuleConfig.JM_OPTION_VER`）直接构造基础 photo/album option：

- **消除注入与泄露**：彻底避免 YAML 引号转义缺陷、`ScannerError` 打印敏感密码以及 `${ENV}` 环境变量 DSL 在路径或插件 kwargs 中被展开；
- **无导入期登录**：`create_jm_option()` 不配置 `after_init` 登录插件，避免构造 option 时发起同步网络登录或将明文账号密码随每次请求克隆；账号登录推迟至启动后由 `JMService.login_if_configured()` 在工作线程执行并同步 cookies；
- **ZIP 插件安全配置**：显式设置 `"log": False`（防止 `jmcomic_log=True` 时上游日志输出明文 ZIP 密码）、`"delete_original_file": False`（避免删除其他并发请求共享的图片），并移除旧版已废弃的 `level` 参数。

每次实际下载时：

1. 调用 `copy_option_with_password()`：复制对应基础 option，显式深拷贝 `base_option.plugins.src_dict`，再在 `after_photo` 或 `after_album` 插件 kwargs 中设置或移除 `encrypt`；
2. 在 `self._client_lock`（`threading.Lock`）保护下使用基础 option 创建 `JmDownloader(base_option)`（复用已预热/登录的 client），随后切换 `downloader.option = request_option`；
3. 在 `with downloader as dler:` 内显式调用 `dler.begin_manifest(detail)`、`try: download ... finally: dler.finish_manifest(detail)`，随后调用 `dler.raise_if_has_exception()`；
4. 只要任意页面或图片下载出现异常，`raise_if_has_exception()` 会抛出错误，`OutputCache` 捕获后立即删除未完成或残缺的输出文件，避免“缺页 PDF/ZIP”污染缓存并兼容 `jmcomic>=2.7.10` 的清单要求。

## 实际文件验证与缓存失效

缓存不保存额外 sidecar，也不依赖配置指纹。当前密码本身就是缓存验证输入：

- **PDF 验证**：先以 `password=""` 试探 `pikepdf.open()`——若未加密直接返回 `password is None`（不会触发 `UserWarning`，也无需线程不安全的 `warnings.catch_warnings()`）；若已加密则要求 `password is not None` 并用目标密码重新打开确认 `is_encrypted` 为真。
- **ZIP 验证**：使用 `pyzipper.AESZipFile` 遍历归档内**全部**非目录条目，要求每个条目的加密标志位（`flag_bits & 0x1`）与预期一致（拒绝混合加密归档），并按 64 KiB 分块流式读取至 EOF 校验密码与 CRC/AES 完整性；总读取解压字节受 `MAX_ZIP_VALIDATION_BYTES`（512 MiB）上限保护，防止 zip-bomb 耗尽内存/CPU。
- 空归档、错误格式、错误密码、混合加密、超限解压或无法读取均视为无效。

因此密码变化、加密开关切换或文件损坏都会在下一次准备时触发重建。验证失败时立即删除目标输出并返回失败，绝不降级发送明文。

## 流式 PDF 修改 MD5 与上传后回收

开启 `jmcomic_modify_real_md5` 且输出格式为 PDF 时：

1. `JMService` 通过 `OutputCache.prepare_and_apply()` 在**继续持有最终输出路径锁**期间调用 `prepare_pdf_with_unique_md5()`，防止复制基础 PDF 时被并发重建修改或删除；
2. `pdf_utils.py` 采用 64 KiB 分块流式复制（不把完整 PDF 两次载入内存），仅读取文件末尾 64 字节定位尾部 `%%EOF`（避免重复追加 `%%EOF`），写入纯 ASCII 十六进制随机注释（`secrets.token_hex(8)`，不含原始 `\r`/`\n` 破坏 PDF 语法）；
3. 输出文件使用 `O_EXCL`（Windows 叠加 `O_BINARY`）独占创建为 `<output_name>_md5_<8hex>.pdf`，严格校验不逃逸缓存目录，任意异常自动删除半成品；
4. 生成的临时副本必须通过同一密码规则二次验证后才能返回；
5. 下载 handler 在上传结束后的 `finally:` 中（仍位于 `cache_usage()` 租约内）调用 `jm.cleanup_ephemeral_output(file_path)` 立即删除临时副本。该方法校验 `modify_md5`、PDF 格式、缓存目录包含关系及 `_md5_[0-9a-f]{8}\.pdf$` 后缀，**绝不删除**标准缓存 `{id}.pdf` 或 `album_{id}...pdf`。

## 体积限制与失败边界

- **文件体积校验**：输出准备成功后、上传前，handler 校验目标文件大小不超过 `jmcomic_max_file_size_mb`（默认 `100` MB，`0` 不限制，`SUPERUSER` 豁免）；超限时明确提示并退回预扣额度，不发起平台上传。
- **失败边界**：
  - 非法 ID 或路径逃逸缓存目录：抛出 `ValueError` 并拒绝操作；
  - 下载中途单页失败或插件未生成目标文件：`raise_if_has_exception()` / 存在性校验失败，清理残片并返回失败；
  - 新输出验证或 MD5 副本复验失败：删除目标/副本并返回失败；
  - 准备返回 `None`、体积超限或平台发送失败/不支持：终止下载流水线，在 `finally:` 中回收临时 MD5 副本并退回预扣额度。

## 维护与测试入口

- 模板与 PDF/ZIP 严格验证：[`test_output_password.py`](../../../tests/units/test_output_password.py)；
- 结构化 option、深拷贝隔离、ZIP `log: False` 与 `${ENV}` 防注入：[`test_jm_option.py`](../../../tests/units/test_jm_option.py)；
- 清单下载、缓存失效、并发、`lock_photos`、MD5 副本与回收：[`test_jm_service.py`](../../../tests/units/test_jm_service.py)；
- 流式 MD5、尾部 `%%EOF` 与路径安全：[`test_pdf_utils.py`](../../../tests/units/test_pdf_utils.py)；
- 缓存读写锁、路径边界与逐项清理：[`test_output_cache.py`](../../../tests/units/test_output_cache.py)；
- 跨平台租约、并发额度预扣/退额与体积限制：[`test_cross_platform.py`](../../../tests/bot/test_cross_platform.py) 与 [`test_security_p0.py`](../../../tests/bot/test_security_p0.py)；
- 配置默认值、范围校验与空字符串：[`test_config.py`](../../../tests/units/test_config.py)。
