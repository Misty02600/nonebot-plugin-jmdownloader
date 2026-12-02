"""迁移和加载存储，然后注册命令、启动钩子与定时任务。"""

from .runtime import get_jm_client, get_storage

# 保持旧版在插件加载时完成磁盘迁移和默认限制初始化。
get_storage()
# 构造 SDK option 时可能触发登录，保持旧版在插件加载时完成这一步。
get_jm_client()

from . import handlers, startup, tasks

__all__ = ["handlers", "startup", "tasks"]
