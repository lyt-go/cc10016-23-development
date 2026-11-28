"""装备管理领域服务：报修后装备失去领用资格，验收合格回执后才恢复。"""
from __future__ import annotations

from typing import Any

from app.services import patrol_shift
from app.services.base import BaseModuleService


class EquipmentMgmtService(BaseModuleService):
    MODULE = "equipment_mgmt"
    ENTITY = "装备档案"
    OPERATION_TERM = "确认领用"
    LIST_FIELDS = [
        "装备名称", "装备类型", "购入日期", "使用状态", "保管人", "存放位置", "上次维护", "备注说明",
        "装备编号", "维修状态", "验收回执号",
    ]
    REQUIRED_FIELDS = ["装备名称", "装备类型", "购入日期"]
    STATUS_ORDER = ["在库", "已领用", "使用中", "待维修"]
    ACTION_RULES = {"确认领用": "已领用", "归还登记": "使用中", "报修处理": "待维修"}
    NEGATIVE_ACTIONS = []
    REPORT_ACTIONS = {"报修处理"}

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        values = dict(values or {})
        if action in self.REPORT_ACTIONS:
            patrol_ref = values.get("patrol_id") or values.get("巡护ID") or values.get("巡护记录ID")
            if patrol_ref not in (None, ""):
                # 从装备页报修时可直接带上巡护，排定巡护替班领用。
                payload = dict(values)
                payload["equipment_id"] = entry_id
                payload.setdefault("team", values.get("team") or values.get("班组") or "")
                result = patrol_shift.report_repair(payload)
                if not result.get("ok"):
                    return None, str(result.get("message") or "报修失败")
                return entry, str(result.get("message") or "已报修")
        if action == "确认领用" and not patrol_shift.is_equipment_eligible(entry):
            return None, (
                f"装备 {patrol_shift.equipment_code(entry)} 为{entry.get('status')}，"
                "尚未收到验收合格回执，不能直接继续出勤"
            )
        if action in self.REPORT_ACTIONS:
            # 没有关联巡护的报修只把装备置为待维修；
            # 需要排定替班领用时走 /api/patrol-shift 报修入口。
            entry["领用资格"] = False
            entry["维修状态"] = "已报修"
        result = super().run_action(entry_id, action)
        if action == "确认领用" and result[0] is not None:
            entry["领用资格"] = False
        if action == "归还登记" and result[0] is not None:
            entry["领用资格"] = True
        return result

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        snapshot["patrol_shift"] = patrol_shift.snapshot_summary()
        return snapshot

