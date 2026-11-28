"""巡护日志领域服务：字段、状态和动作来自业务配置，提交日志会消费巡护替班领用。"""
from __future__ import annotations

from typing import Any

from app.services import patrol_shift
from app.services.base import BaseModuleService


class PatrolRecordService(BaseModuleService):
    MODULE = "patrol_record"
    ENTITY = "巡护日志"
    OPERATION_TERM = "提交日志"
    LIST_FIELDS = [
        "巡护路线", "巡护人员", "责任班组", "巡护路段", "发现情况", "威胁类型", "处置措施",
        "巡护日期", "环境条件", "备注说明",
        "实际出勤装备编号", "出勤装备来源", "领用凭据号",
    ]
    REQUIRED_FIELDS = ["巡护路线", "巡护人员", "发现情况"]
    STATUS_ORDER = ["待填写", "已填写", "已审阅", "需跟进"]
    ACTION_RULES = {"提交日志": "已填写", "审阅通过": "已审阅", "标记跟进": "需跟进"}
    NEGATIVE_ACTIONS = []
    ATTENDANCE_ACTIONS = {"提交日志"}

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """提交日志时先消费该巡护的替班领用，再按动作规则流转状态。"""
        if action in self.ATTENDANCE_ACTIONS:
            entry = self.get_entry(entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if entry.get("status") in ("已审阅", "需跟进"):
                # 已归档出勤日志保持原有凭据，不回到待填写。
                return entry, f"{self.ENTITY}已{action}"
            payload = dict(values or {})
            consumed = patrol_shift.consume_patrol_shift(entry_id, payload)
            if consumed is not None and not consumed.get("ok"):
                return None, str(consumed.get("message") or "巡护替班领用尚未完成，不能提交日志")
        return super().run_action(entry_id, action)

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        snapshot["patrol_shift"] = patrol_shift.snapshot_summary()
        return snapshot
