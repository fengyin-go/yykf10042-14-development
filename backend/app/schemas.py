"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    values: dict[str, Any] | None = None


class BatchRetestPayload(BaseModel):
    """通信检查批量送信号复测：勾选的检查 id 列表与送测人。"""

    ids: list[int] = Field(default_factory=list)
    operator: str = ""


class ClaimPayload(BaseModel):
    """按原检查号领取检测台；重复领取按既有登记返回，避免占第二个台位。"""

    model_config = ConfigDict(populate_by_name=True)

    inspection_no: str = Field(alias="原检查号")
    device: str = Field(default="", alias="通信设备")
    bench: str | None = Field(default=None, alias="台位")
    operator: str = Field(default="", alias="送测人")
