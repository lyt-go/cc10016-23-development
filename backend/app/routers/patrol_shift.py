"""巡护替班领用接口：报修排班、备用签出/签收、验收回执、交接与出勤提交。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.schemas import ActionResult
from app.services import patrol_shift
from app.store import store

router = APIRouter(prefix="/api/patrol-shift", tags=["巡护替班领用"])


def _work(work: dict[str, Any] | None, message: str = "替班工作不存在") -> dict[str, Any]:
    if work is None:
        raise HTTPException(status_code=404, detail=message)
    return work


def _apply(result: dict[str, Any], *, status_code: int = 400) -> ActionResult:
    if not result.get("ok"):
        raise HTTPException(status_code=status_code, detail=result.get("message", "操作失败"))
    return ActionResult(
        ok=True,
        message=result.get("message", ""),
        entry=result.get("entry"),
        decision=result.get("decision"),
        credential=result.get("credential"),
        patrol=result.get("patrol") or result.get("log"),
        released_backup=result.get("released_backup"),
        equipment=result.get("equipment"),
        duplicate=result.get("duplicate"),
        released=result.get("released"),
    )


@router.get("", response_model=list[dict])
def list_shifts(
    status: str | None = Query(default=None),
    patrol_id: int | None = Query(default=None),
    team: str | None = Query(default=None),
) -> list[dict[str, Any]]:
    """列出替班工作；可按状态、巡护或班组筛选。"""
    return patrol_shift.list_shifts(status=status, patrol_id=patrol_id, team=team)


@router.get("/summary")
def shift_summary() -> dict[str, Any]:
    """替班工作状态统计。"""
    return patrol_shift.snapshot_summary()


@router.get("/by-patrol/{patrol_id}")
def get_by_patrol(patrol_id: int) -> dict[str, Any]:
    """按巡护记录查询有效替班工作。"""
    return _work(
        patrol_shift.get_shift_by_patrol(patrol_id),
        f"巡护 {patrol_id} 没有有效替班工作",
    )


@router.get("/patrol/{patrol_id}/equipment")
def get_patrol_equipment(patrol_id: int) -> dict[str, Any]:
    """查询巡护日志实际使用的设备与保留下来的领用凭据。"""
    if store.find("patrol_record", patrol_id) is None:
        raise HTTPException(status_code=404, detail=f"巡护记录 {patrol_id} 不存在")
    return _work(patrol_shift.patrol_equipment(patrol_id))


@router.post("", response_model=ActionResult)
def create_repair(payload: dict[str, Any]) -> ActionResult:
    """装备报修并为巡护排定替班领用。"""
    result = patrol_shift.report_repair(payload)
    return _apply(result)


@router.post("/repair", response_model=ActionResult)
def create_repair_alias(payload: dict[str, Any]) -> ActionResult:
    """报修入口别名，等价于 POST /api/patrol-shift。"""
    return create_repair(payload)


@router.post("/report-repair", response_model=ActionResult)
def create_repair_alias_two(payload: dict[str, Any]) -> ActionResult:
    """报修入口别名，便于外部系统按语义路径调用。"""
    return create_repair(payload)


@router.post("/acceptance", response_model=ActionResult)
def record_acceptance(payload: dict[str, Any]) -> ActionResult:
    """维修组验收接口：按装备或替班工作登记验收回执。"""
    result = patrol_shift.record_acceptance(payload)
    return _apply(result)


@router.get("/{shift_id}")
def get_shift(shift_id: int) -> dict[str, Any]:
    return _work(patrol_shift.get_shift(shift_id), f"替班工作 {shift_id} 不存在")


@router.get("/{shift_id}/decision")
def get_decision(shift_id: int) -> dict[str, Any]:
    """给领队的交接建议：能否按原装备上路，还是该收备机。"""
    result = patrol_shift.get_decision(shift_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("message", "替班工作不存在"))
    return result


@router.post("/acceptance/{equipment_id}", response_model=ActionResult)
def accept_for_equipment(equipment_id: int, payload: dict[str, Any] | None = None) -> ActionResult:
    """按装备 ID 登记验收回执。"""
    result = patrol_shift.record_acceptance(payload or {}, equipment_id=equipment_id)
    return _apply(result)


@router.post("/{shift_id}/acceptance", response_model=ActionResult)
def accept_for_shift(shift_id: int, payload: dict[str, Any] | None = None) -> ActionResult:
    """按替班工作登记原装备验收回执。"""
    result = patrol_shift.record_acceptance(payload or {}, shift_id=shift_id)
    return _apply(result)


@router.post("/{shift_id}/checkout-backup", response_model=ActionResult)
def checkout_backup(shift_id: int, payload: dict[str, Any] | None = None) -> ActionResult:
    """库管签出备用装备，登记待送达。"""
    result = patrol_shift.checkout_backup(shift_id, payload or {})
    return _apply(result)


@router.post("/{shift_id}/sign-replacement", response_model=ActionResult)
def sign_replacement(shift_id: int, payload: dict[str, Any] | None = None) -> ActionResult:
    """责任班组签收替换装备；其他班组会被拒绝。"""
    result = patrol_shift.sign_replacement(shift_id, payload or {})
    return _apply(result)


@router.post("/{shift_id}/release-backup", response_model=ActionResult)
def release_backup(shift_id: int, payload: dict[str, Any] | None = None) -> ActionResult:
    """库管收回未使用的备用名额。"""
    result = patrol_shift.release_backup(shift_id, payload or {})
    return _apply(result)


@router.post("/{shift_id}/handover", response_model=ActionResult)
def confirm_handover(shift_id: int, payload: dict[str, Any] | None = None) -> ActionResult:
    """领队确认交接，选择唯一一台实际出勤装备。"""
    result = patrol_shift.confirm_handover(shift_id, payload or {})
    return _apply(result)


@router.post("/{shift_id}/attendance", response_model=ActionResult)
def submit_attendance(shift_id: int, payload: dict[str, Any] | None = None) -> ActionResult:
    """提交出勤，消费领用凭据并写入巡护日志。"""
    result = patrol_shift.submit_attendance(shift_id, payload or {})
    return _apply(result)
