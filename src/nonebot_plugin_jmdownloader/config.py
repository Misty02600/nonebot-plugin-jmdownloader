"""插件配置"""

from typing import Self

from nonebot import logger
from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator

from .core.enums import GroupListMode, OutputFormat


def _warn_if_json_coerced(field_name: str, value: object) -> None:
    """当 NoneBot .env JSON 预解析将密码/用户名转为 bool 或 float 时记录告警。"""
    if isinstance(value, (bool, float)):
        env_key = field_name.upper()
        logger.warning(
            f"配置项 {field_name} 被 .env JSON 预解析为 {type(value).__name__}，"
            f"可能与原始文本不一致；请在 .env 中使用 JSON 字符串引号包裹（例如 {env_key}='\"your_value\"'）"
        )


class PluginConfig(BaseModel):
    """插件配置"""

    # JM 服务
    jmcomic_log: bool = Field(default=False, description="是否启用JMComic API日志")
    jmcomic_proxies: str = Field(default="system", description="代理配置")
    jmcomic_thread_count: int = Field(
        default=10, ge=1, le=64, description="下载线程数量"
    )
    jmcomic_username: str | None = Field(default=None, description="JM登录用户名")
    jmcomic_password: str | None = Field(
        default=None, repr=False, description="JM登录密码"
    )
    jmcomic_output_format: OutputFormat = Field(
        default=OutputFormat.PDF,
        description="输出格式：pdf 或 zip",
    )
    jmcomic_zip_password: str | None = Field(
        default=None,
        description="ZIP 压缩包密码模板（未配置时不加密，{id} 表示当前本子 ID）",
    )
    jmcomic_pdf_password: str | None = Field(
        default=None,
        description="PDF 密码模板（未配置时不加密，{id} 表示当前本子 ID）",
    )
    jmcomic_modify_real_md5: bool = Field(
        default=False, description="是否修改PDF的MD5值（仅PDF格式有效）"
    )

    # 数据管理
    jmcomic_group_list_mode: GroupListMode = Field(
        default=GroupListMode.BLACKLIST,
        description="群列表模式：blacklist（默认禁用）/ whitelist（默认启用）",
    )
    jmcomic_allow_groups: bool | None = Field(
        default=None,
        description="[废弃] 请使用 jmcomic_group_list_mode，True=whitelist, False=blacklist",
    )
    jmcomic_allow_private: bool = Field(default=True, description="是否允许私聊功能")
    jmcomic_user_limits: int = Field(
        default=5, ge=0, description="每位用户的每周下载限制次数"
    )
    jmcomic_punish_on_violation: bool = Field(
        default=True,
        description="当用户下载违规内容时是否惩罚（禁言+拉黑），超管/管理员/群主始终免惩罚",
    )
    jmcomic_allow_album_download: bool = Field(
        default=False, description="是否允许使用本子集下载功能"
    )

    # 服务层
    jmcomic_results_per_page: int = Field(
        default=20, gt=0, description="每页显示的搜索结果数量"
    )
    jmcomic_max_page_count: int = Field(
        default=150, ge=0, description="单次下载最大页数限制，0表示不限制"
    )
    jmcomic_max_file_size_mb: int = Field(
        default=100, ge=0, description="单次发送最大文件体积（MB），0表示不限制"
    )

    @field_validator("jmcomic_output_format", "jmcomic_group_list_mode", mode="before")
    @classmethod
    def normalize_case_insensitive_enums(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("jmcomic_allow_groups", mode="before")
    @classmethod
    def normalize_allow_groups(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return None if not stripped else stripped
        return value

    @field_validator("jmcomic_proxies", mode="after")
    @classmethod
    def validate_proxies(cls, value: str) -> str:
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("jmcomic_proxies 不能包含换行符或控制字符")
        stripped = value.strip()
        if not stripped:
            raise ValueError("jmcomic_proxies 不能为空或纯空白字符串")
        return stripped

    @field_validator("jmcomic_password", "jmcomic_username", mode="before")
    @classmethod
    def convert_to_string(cls, v: object, info: ValidationInfo) -> str | None:
        if v is None:
            return None
        _warn_if_json_coerced(info.field_name or "jmcomic_password", v)
        return str(v)

    @field_validator("jmcomic_zip_password", "jmcomic_pdf_password", mode="before")
    @classmethod
    def normalize_output_password(
        cls, value: object, info: ValidationInfo
    ) -> str | None:
        if value is None or value == "":
            return None
        _warn_if_json_coerced(info.field_name or "jmcomic_password", value)
        return str(value)

    @model_validator(mode="after")
    def resolve_group_mode(self) -> Self:
        """处理废弃配置 jmcomic_allow_groups；显式设置 jmcomic_group_list_mode 时优先后者。"""
        if self.jmcomic_allow_groups is not None:
            if "jmcomic_group_list_mode" in self.model_fields_set:
                logger.warning(
                    "配置项 jmcomic_allow_groups 已废弃，且与显式设置的 "
                    "jmcomic_group_list_mode 同时存在，将优先使用 jmcomic_group_list_mode"
                )
            else:
                resolved_mode = (
                    GroupListMode.WHITELIST
                    if self.jmcomic_allow_groups
                    else GroupListMode.BLACKLIST
                )
                logger.warning(
                    "配置项 jmcomic_allow_groups 已废弃，请改用 "
                    f"jmcomic_group_list_mode={resolved_mode.value}"
                )
                self.jmcomic_group_list_mode = resolved_mode
        return self
