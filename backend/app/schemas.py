"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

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
    # 替班链路的附加结果：交接建议、领用凭据、巡护日志与收回的备机等。
    decision: dict[str, Any] | None = None
    credential: dict[str, Any] | None = None
    patrol: dict[str, Any] | None = None
    released_backup: dict[str, Any] | None = None
    equipment: dict[str, Any] | None = None
    duplicate: bool | None = None
    released: bool | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 需要补充参数的动作用 values 传结构化字段（如巡护ID、备用装备ID）。
    values: dict[str, Any] = Field(default_factory=dict)
