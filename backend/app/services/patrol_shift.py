"""巡护替班领用领域服务。

把「装备报修」和「巡护出勤」串成一条可审计的链路：

* 报修：为某个巡护排定一个替班工作，原装备立即失去领用资格（待维修）。
* 签出备用：库管为替班工作签出一台合格备用装备，登记待送达。
* 签收替换：只有实际负责该巡护路段的班组可以签收，未送达前不能记入任务。
* 验收回执：维修组通过验收接口送回合格回执后，原装备才恢复领用资格。
* 交接确认：领队在原装备/备用装备之间确认一台实际出勤设备；选择原装备时，
  尚未送达的备用名额会被库管收回。
* 提交日志：巡护日志消费替班领用，固化实际出勤装备与领用凭据；同一巡护只兑现
  一台装备，已完成日志的凭据不会被后续回执改写。

数据独立于 18 个基础业务表保存，避免污染通用资源模块的统计口径。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable

from app.store import store

# 一个巡护同时只允许一个“有效”的替班工作。
ACTIVE_STATUSES = ("待安排", "待送达", "待选择", "待交接", "待出勤")
FINAL_STATUSES = ("已完成", "已关闭")
FAIL_RESULTS = ("不合格", "不通过", "未通过", "failed", "NG")

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _pick(payload: dict[str, Any] | None, names: Iterable[str]) -> Any:
    """按多个可能的字段名取值，兼容不同调用方的入参命名。"""
    for name in names:
        if payload and name in payload and payload[name] not in (None, ""):
            return payload[name]
    return None


class PatrolShiftStore:
    """替班工作与领用凭据的内存仓库。"""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._shifts: list[dict[str, Any]] = []
        self._credentials: list[dict[str, Any]] = []
        self._counter = 0
        self._credential_counter = 0

    def shifts(self) -> list[dict[str, Any]]:
        return self._shifts

    def credentials(self) -> list[dict[str, Any]]:
        return self._credentials

    def next_id(self) -> int:
        self._counter += 1
        return self._counter

    def next_credential_id(self) -> str:
        self._credential_counter += 1
        return f"LOAN-{self._credential_counter:04d}"

    def find(self, shift_id: int) -> dict[str, Any] | None:
        for shift in self._shifts:
            if int(shift.get("id", 0)) == int(shift_id):
                return shift
        return None

    def find_by_patrol(self, patrol_id: int, *, include_closed: bool = False) -> dict[str, Any] | None:
        for shift in self._shifts:
            if int(shift.get("patrol_id") or 0) != int(patrol_id):
                continue
            if not include_closed and shift.get("status") == "已关闭":
                continue
            return shift
        return None

    def active_for_equipment(self, equipment_id: int) -> dict[str, Any] | None:
        for shift in self._shifts:
            if shift.get("status") in FINAL_STATUSES:
                continue
            if shift.get("original_equipment_id") == equipment_id:
                return shift
            if shift.get("backup_equipment_id") == equipment_id:
                return shift
        return None


shift_store = PatrolShiftStore()


# ---------------------------------------------------------------------------
# 装备辅助函数
# ---------------------------------------------------------------------------


def _equipment_by_id(equipment_id: int | None) -> dict[str, Any] | None:
    if equipment_id is None:
        return None
    return store.find("equipment_mgmt", int(equipment_id))


def equipment_code(equipment: dict[str, Any] | None) -> str:
    if not equipment:
        return ""
    for field in ("装备编号", "装备名称"):
        value = _text(equipment.get(field))
        if value:
            return value
    return f"EQ-{equipment.get('id')}"


def _equipment_name(equipment: dict[str, Any] | None) -> str:
    if not equipment:
        return ""
    return _text(equipment.get("装备名称")) or equipment_code(equipment)


def find_equipment(reference: Any) -> dict[str, Any] | None:
    """按 ID、装备编号或装备名称查找装备。"""
    if reference is None or reference == "":
        return None
    entry_id = _as_int(reference)
    if entry_id is not None:
        found = _equipment_by_id(entry_id)
        if found is not None:
            return found
    needle = _text(reference)
    if not needle:
        return None
    for equipment in store.rows("equipment_mgmt"):
        if needle in {_text(equipment.get("装备编号")), _text(equipment.get("装备名称"))}:
            return equipment
    return None


def is_equipment_eligible(equipment: dict[str, Any] | None) -> bool:
    """待维修装备没有领用资格；其余在库/已归还装备才可重新签出。"""
    if not equipment:
        return False
    if equipment.get("status") == "待维修":
        return False
    if equipment.get("领用资格") is False:
        return False
    if _text(equipment.get("维修状态")) in ("已报修", "维修中", "待验收"):
        return False
    return True


def _mark_pending_repair(equipment: dict[str, Any], patrol_id: int | None = None) -> None:
    equipment["status"] = "待维修"
    equipment["领用资格"] = False
    equipment["维修状态"] = "已报修"
    equipment["报修巡护ID"] = patrol_id
    equipment["报修时间"] = _now()


def _restore_equipment(equipment: dict[str, Any], receipt_no: str | None) -> None:
    equipment["status"] = "在库"
    equipment["领用资格"] = True
    equipment["维修状态"] = "验收合格"
    equipment["验收回执号"] = receipt_no or ""
    equipment["验收时间"] = _now()


def _patrol_team(patrol: dict[str, Any] | None) -> str:
    if not patrol:
        return ""
    for field in ("责任班组", "巡护班组", "班组", "巡护人员"):
        value = _text(patrol.get(field))
        if value:
            return value
    return ""


def _patrol_route(patrol: dict[str, Any] | None) -> str:
    if not patrol:
        return ""
    return _text(patrol.get("巡护路线"))


def _patrol_section(patrol: dict[str, Any] | None, fallback: str = "") -> str:
    if not patrol:
        return fallback
    for field in ("巡护路段", "路段", "巡护路线"):
        value = _text(patrol.get(field))
        if value:
            return value
    return fallback


def _patrol_label(patrol: dict[str, Any] | None, patrol_id: int | None) -> str:
    if patrol:
        return _text(patrol.get("巡护路线")) or f"巡护#{patrol_id}"
    return f"巡护#{patrol_id}" if patrol_id is not None else "未关联巡护"


def _actor_team(payload: dict[str, Any] | None, shift: dict[str, Any] | None = None) -> str:
    """识别调用方班组；operator 只有在明显是班组名时才参与鉴权。"""
    payload = payload or {}
    team = _text(_pick(payload, (
        "team", "team_name", "actor_team", "responsible_team",
        "班组", "签收班组", "领队班组", "责任班组",
    )))
    if team:
        return team
    operator = _text(_pick(payload, ("operator", "actor", "user", "操作人")))
    if not operator:
        return ""
    if shift is not None and operator == shift.get("team"):
        return operator
    if operator.endswith(("班", "组", "队")):
        return operator
    return ""


# ---------------------------------------------------------------------------
# 状态与凭据
# ---------------------------------------------------------------------------


def _recompute_status(shift: dict[str, Any]) -> str:
    if shift.get("status") in FINAL_STATUSES:
        return str(shift["status"])
    if shift.get("handover_status") == "已交接":
        shift["status"] = "待出勤"
        return "待出勤"
    original_ready = bool(shift.get("original_available"))
    backup_status = shift.get("backup_status")
    if original_ready and backup_status in ("待送达", "已签收"):
        shift["status"] = "待选择"
    elif original_ready:
        shift["status"] = "待交接"
    elif backup_status == "已签收":
        shift["status"] = "待交接"
    elif backup_status == "待送达":
        shift["status"] = "待送达"
    else:
        shift["status"] = "待安排"
    return str(shift["status"])


def _create_credential(
    shift: dict[str, Any], equipment: dict[str, Any], status: str, note: str = ""
) -> dict[str, Any]:
    credential = {
        "id": shift_store.next_credential_id(),
        "shift_id": shift["id"],
        "patrol_id": shift.get("patrol_id"),
        "equipment_id": equipment.get("id"),
        "equipment_code": equipment_code(equipment),
        "team": shift.get("team"),
        "status": status,
        "note": note,
        "created_at": _now(),
        "updated_at": _now(),
    }
    shift_store.credentials().append(credential)
    return credential


def _credential_for(shift: dict[str, Any], equipment_id: int) -> dict[str, Any] | None:
    for credential in reversed(shift_store.credentials()):
        if credential.get("shift_id") == shift.get("id") and credential.get("equipment_id") == equipment_id:
            return credential
    return None


def _set_credential_status(
    shift: dict[str, Any], equipment_id: int, status: str, note: str = ""
) -> dict[str, Any] | None:
    credential = _credential_for(shift, equipment_id)
    if credential is not None:
        credential["status"] = status
        credential["updated_at"] = _now()
        if note:
            credential["note"] = note
    return credential


def _active_credential(shift: dict[str, Any]) -> dict[str, Any] | None:
    actual_id = shift.get("actual_equipment_id")
    if actual_id is not None:
        credential = _credential_for(shift, int(actual_id))
        if credential is not None:
            return credential
    if shift.get("credential_id"):
        for credential in shift_store.credentials():
            if credential.get("id") == shift["credential_id"]:
                return credential
    return None


def _event(shift: dict[str, Any], action: str, message: str, operator: str = "") -> None:
    shift.setdefault("events", []).append({
        "action": action,
        "message": message,
        "operator": operator,
        "at": _now(),
    })
    shift["updated_at"] = _now()


def _result(ok: bool, message: str, work: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"ok": ok, "message": message}
    if work is not None:
        payload["entry"] = work
        payload["work"] = work
    payload.update(extra)
    return payload


# ---------------------------------------------------------------------------
# 报修 / 签出 / 签收 / 验收 / 交接 / 出勤
# ---------------------------------------------------------------------------


def report_repair(payload: dict[str, Any] | None) -> dict[str, Any]:
    """为巡护排定替班工作。同一巡护重复报修只保留一个有效工作。"""
    payload = payload or {}
    patrol_id = _as_int(_pick(payload, (
        "patrol_id", "patrol_record_id", "patrolId", "巡护记录ID", "巡护ID",
    )))
    patrol = store.find("patrol_record", patrol_id) if patrol_id is not None else None
    if patrol_id is not None and patrol is None:
        return _result(False, f"巡护记录 {patrol_id} 不存在或已归档")

    original_ref = _pick(payload, (
        "original_equipment_id", "equipment_id", "original_equipment_code", "equipment_code",
        "原装备ID", "原装备编号", "原装装备", "装备编号",
    ))
    original = find_equipment(original_ref)
    if original is None:
        return _result(False, "未找到要报修的原装备，请提供有效的装备 ID 或编号")

    if patrol is None:
        shift = shift_store.active_for_equipment(int(original.get("id")))
        if shift is not None and shift.get("status") not in FINAL_STATUSES:
            return _result(
                True,
                f"原装备已在替班工作#{shift['id']}中报修，重复提交已合并，未新建工作",
                shift,
                duplicate=True,
                created=False,
            )
        # 没有关联巡护的报修只把装备置为待维修，不排定替班工作。
        _mark_pending_repair(original, None)
        return _result(
            True,
            f"装备 {equipment_code(original)} 已报修，待维修期间失去领用资格；"
            "如需排定巡护替班，请提供巡护记录",
            None,
            equipment=original,
            created=False,
        )

    team = _text(_pick(payload, (
        "team", "team_name", "responsible_team", "actor_team",
        "班组", "责任班组", "巡护班组",
    ))) or _patrol_team(patrol)
    if not team:
        return _result(False, "缺少负责该巡护路段的班组，无法排定替班领用")

    # 同一巡护只保留一个有效替班工作；重复报修合并到已有工作。
    if patrol_id is not None:
        existing = shift_store.find_by_patrol(patrol_id)
        if existing is not None:
            return _result(
                True,
                f"该巡护已有有效替班工作#{existing['id']}，重复报修已合并，未新建工作",
                existing,
                duplicate=True,
                created=False,
            )
    for shift in shift_store.shifts():
        if shift.get("status") in FINAL_STATUSES:
            continue
        if shift.get("original_equipment_id") == original.get("id"):
            if shift.get("patrol_id") != patrol_id:
                return _result(
                    False,
                    f"原装备已在巡护 {shift.get('patrol_id')} 的替班工作#{shift['id']}中报修，"
                    "不能同时为另一个巡护排定替班",
                    shift,
                )
            return _result(
                True,
                f"原装备已在替班工作#{shift['id']}中报修，重复提交已合并",
                shift,
                duplicate=True,
                created=False,
            )

    route = _text(_pick(payload, ("route", "巡护路线"))) or _patrol_route(patrol)
    section = _text(_pick(payload, (
        "section", "patrol_section", "路段", "巡护路段",
    ))) or _patrol_section(patrol, route)
    operator = _text(_pick(payload, ("operator", "actor", "user", "操作人")))

    _mark_pending_repair(original, patrol_id)

    shift_id = shift_store.next_id()
    shift: dict[str, Any] = {
        "id": shift_id,
        "patrol_id": patrol_id,
        "route": route or _patrol_label(patrol, patrol_id),
        "section": section or route or _patrol_label(patrol, patrol_id),
        "team": team,
        "status": "待安排",
        "repair_status": "已报修",
        "repair_reported_at": _now(),
        "original_equipment_id": original.get("id"),
        "original_equipment_code": equipment_code(original),
        "original_equipment_name": _equipment_name(original),
        "original_available": False,
        "acceptance_receipt": None,
        "acceptance_result": None,
        "acceptance_at": None,
        "backup_equipment_id": None,
        "backup_equipment_code": None,
        "backup_equipment_name": None,
        "backup_status": None,
        "backup_checkout_id": None,
        "backup_delivered": False,
        "backup_delivered_at": None,
        "backup_released": False,
        "released_at": None,
        "actual_equipment_id": None,
        "actual_equipment_code": None,
        "actual_equipment_name": None,
        "equipment_source": None,
        "handover_status": "待交接",
        "handover_receipt": None,
        "handover_at": None,
        "credential_id": None,
        "patrol_settled": False,
        "completed_at": None,
        "created_at": _now(),
        "updated_at": _now(),
        "events": [],
    }
    shift_store.shifts().append(shift)
    _event(shift, "报修", f"原装备 {shift['original_equipment_code']} 报修，已排定替班领用", operator)
    _event(shift, "失去领用资格", "待维修装备在验收合格前不能继续出勤", operator)
    return _result(
        True,
        f"已为{shift['route']}排定替班工作#{shift_id}，原装备 {shift['original_equipment_code']} 待维修，验收合格前不能出勤",
        shift,
        created=True,
        duplicate=False,
    )


def checkout_backup(shift_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """库管签出备用装备，登记为待送达（尚未记入任务）。"""
    payload = payload or {}
    shift = shift_store.find(shift_id)
    if shift is None:
        return _result(False, f"替班工作 {shift_id} 不存在")
    if shift.get("status") in FINAL_STATUSES:
        return _result(False, f"替班工作#{shift_id} 已结束，不能再签出备用装备", shift)
    if shift.get("handover_status") == "已交接" or shift.get("actual_equipment_id") is not None:
        return _result(False, f"替班工作#{shift_id} 已确认实际出勤装备，不能再签出备用装备", shift)

    if shift.get("backup_equipment_id") and shift.get("backup_status") != "已收回":
        backup = _equipment_by_id(shift.get("backup_equipment_id"))
        return _result(
            True,
            f"替班工作#{shift_id} 已签出备用装备 {shift.get('backup_equipment_code')}，不能重复占用名额",
            shift,
            duplicate=True,
            backup=backup,
        )

    backup_ref = _pick(payload, (
        "backup_equipment_id", "replacement_equipment_id", "backup_equipment_code",
        "备机ID", "备机编号", "替换装备ID", "替代装备",
    ))
    backup = find_equipment(backup_ref)
    if backup is None:
        return _result(False, "未找到可签出的备用装备")
    if backup.get("id") == shift.get("original_equipment_id"):
        return _result(False, "备用装备不能与原装备是同一台，同一巡护只兑现一台实际出勤设备")
    if not is_equipment_eligible(backup):
        return _result(
            False,
            f"备用装备 {equipment_code(backup)} 当前为{backup.get('status')}，没有领用资格，不能签出",
            shift,
        )
    occupied = shift_store.active_for_equipment(int(backup.get("id")))
    if occupied is not None and occupied.get("id") != shift_id:
        return _result(
            False,
            f"备用装备 {equipment_code(backup)} 已被替班工作#{occupied['id']}占用，不能重复签出",
            shift,
        )

    team = _text(_pick(payload, ("team", "team_name", "responsible_team", "班组", "责任班组")))
    operator = _text(_pick(payload, ("operator", "actor", "user", "操作人", "库管")))
    if team and shift.get("team") and team != shift.get("team"):
        return _result(
            False,
            f"备用装备只能签给实际负责该巡护路段的{shift.get('team')}，{team}无权占用",
            shift,
        )

    backup["status"] = "已领用"
    backup["领用资格"] = False
    backup["领用替班ID"] = shift_id
    backup["领用时间"] = _now()
    credential = _create_credential(shift, backup, "待签收", "库管已签出，尚未送达")
    shift.update({
        "backup_equipment_id": backup.get("id"),
        "backup_equipment_code": equipment_code(backup),
        "backup_equipment_name": _equipment_name(backup),
        "backup_status": "待送达",
        "backup_checkout_id": credential["id"],
        "backup_delivered": False,
        "backup_delivered_at": None,
        "backup_released": False,
        "released_at": None,
    })
    _recompute_status(shift)
    _event(
        shift,
        "签出备用",
        f"库管签出备用装备 {shift['backup_equipment_code']}（凭据 {credential['id']}），等待送达；未送达前不记入巡护任务",
        operator,
    )
    return _result(
        True,
        f"已签出备用装备 {shift['backup_equipment_code']}，当前待送达；送达并由{shift['team']}签收前不能出勤",
        shift,
        credential=credential,
        backup=backup,
    )


def sign_replacement(shift_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """班组签收替换装备；仅实际负责该巡护路段的班组可以签收。"""
    payload = payload or {}
    shift = shift_store.find(shift_id)
    if shift is None:
        return _result(False, f"替班工作 {shift_id} 不存在")
    if not shift.get("backup_equipment_id") or shift.get("backup_status") == "已收回":
        return _result(False, f"替班工作#{shift_id} 尚未签出备用装备，无法签收", shift)
    if shift.get("status") in FINAL_STATUSES:
        return _result(False, f"替班工作#{shift_id} 已结束，不能再签收替换装备", shift)

    actor_team = _actor_team(payload, shift)
    if actor_team and actor_team != shift.get("team"):
        _event(shift, "拒绝签收", f"{actor_team}不是该巡护路段的责任班组，拒绝签收替换装备")
        return _result(
            False,
            f"仅实际负责该巡护路段的{shift.get('team')}可以签收替换装备，{actor_team}无权拿走待交接设备",
            shift,
            rejected=True,
            unauthorized=True,
        )

    if shift.get("backup_status") == "已签收":
        return _result(
            True,
            f"备用装备 {shift['backup_equipment_code']} 已由{shift['team']}签收，无需重复签收",
            shift,
            duplicate=True,
        )
    if shift.get("handover_status") == "已交接" or shift.get("actual_equipment_id") is not None:
        return _result(False, f"替班工作#{shift_id} 已确认实际出勤装备，不能重复签收", shift)

    backup = _equipment_by_id(shift.get("backup_equipment_id"))
    if backup is None:
        return _result(False, "备用装备档案不存在，无法签收", shift)

    shift["backup_status"] = "已签收"
    shift["backup_delivered"] = True
    shift["backup_delivered_at"] = _now()
    _set_credential_status(shift, int(backup["id"]), "已签收", f"{shift['team']}签收替换装备")
    _recompute_status(shift)
    _event(
        shift,
        "签收替换",
        f"{shift['team']}签收备用装备 {shift['backup_equipment_code']}，等待领队交接确认",
        actor_team,
    )
    return _result(True, f"{shift['team']}已签收备用装备 {shift['backup_equipment_code']}", shift, backup=backup)


def _apply_acceptance(
    equipment: dict[str, Any],
    shift: dict[str, Any] | None,
    receipt_no: str,
    result: str,
    operator: str,
) -> None:
    passed = result not in FAIL_RESULTS
    settled_as_actual = bool(
        shift is not None
        and shift.get("status") == "已完成"
        and shift.get("actual_equipment_id") == equipment.get("id")
    )
    if passed:
        _restore_equipment(equipment, receipt_no)
        if settled_as_actual:
            # 已完成出勤的日志保持原有领用凭据，实际使用中的装备状态不被迟到回执改写。
            equipment["status"] = "使用中"
            equipment["领用资格"] = False
            equipment["使用替班ID"] = shift.get("id")
    else:
        equipment["status"] = "待维修"
        equipment["领用资格"] = False
        equipment["维修状态"] = "验收不合格"
        equipment["验收回执号"] = receipt_no
        equipment["验收时间"] = _now()
    if shift is not None:
        shift["acceptance_receipt"] = receipt_no
        shift["acceptance_result"] = "合格" if passed else "不合格"
        shift["acceptance_at"] = _now()
        if passed:
            shift["original_available"] = True
            shift["repair_status"] = "验收合格"
            _recompute_status(shift)
            _event(shift, "验收合格", f"收到验收回执 {receipt_no}，原装备恢复领用资格", operator)
        else:
            shift["original_available"] = False
            shift["repair_status"] = "验收不合格"
            _event(shift, "验收不合格", f"收到验收回执 {receipt_no}，原装备仍不能出勤", operator)


def record_acceptance(
    payload: dict[str, Any] | None = None,
    *,
    shift_id: int | None = None,
    equipment_id: int | None = None,
) -> dict[str, Any]:
    """登记维修组的验收回执；合格后原装备恢复领用资格。"""
    payload = payload or {}
    shift = shift_store.find(shift_id) if shift_id is not None else None
    if shift is None:
        shift_ref = _as_int(_pick(payload, (
            "shift_id", "work_id", "patrol_shift_id", "替班工作ID",
        )))
        if shift_ref is not None:
            shift = shift_store.find(shift_ref)
    if shift is None:
        patrol_ref = _as_int(_pick(payload, ("patrol_id", "patrol_record_id", "巡护记录ID")))
        if patrol_ref is not None:
            shift = shift_store.find_by_patrol(patrol_ref)
    equipment_ref = equipment_id
    if equipment_ref is None:
        equipment_ref = _pick(payload, (
            "equipment_id", "original_equipment_id", "equipment_code",
            "装备ID", "原装备ID", "装备编号",
        ))
    equipment = find_equipment(equipment_ref)
    if equipment is None and shift is not None:
        equipment = _equipment_by_id(shift.get("original_equipment_id"))
    if equipment is None:
        return _result(False, "未找到需要验收的装备", shift)

    receipt_no = _text(_pick(payload, (
        "receipt_no", "receipt", "acceptance_receipt", "acceptance_no", "回执号", "验收回执号",
    ))) or f"ACC-{equipment.get('id')}-{int(datetime.now(timezone.utc).timestamp())}"
    result = _text(_pick(payload, (
        "result", "acceptance_result", "验收结果", "status",
    ))) or "合格"
    operator = _text(_pick(payload, ("operator", "actor", "user", "维修组", "操作人")))

    if shift is None:
        shift = shift_store.active_for_equipment(int(equipment.get("id")))
    if shift is None:
        # 迟到回执可能针对已经完成出勤的装备：保持日志凭据与实际装备状态不变。
        for candidate in reversed(shift_store.shifts()):
            if candidate.get("status") != "已完成":
                continue
            if equipment.get("id") in (
                candidate.get("actual_equipment_id"), candidate.get("original_equipment_id")
            ):
                return _result(
                    True,
                    (
                        f"装备 {equipment_code(equipment)} 已在替班工作#{candidate['id']}中完成出勤，"
                        f"实际出勤装备与领用凭据 {candidate.get('credential_id')} 保持不变"
                    ),
                    candidate,
                    equipment=equipment,
                    settled=True,
                    decision=_build_decision(candidate),
                )
    if shift is not None and shift.get("original_equipment_id") != equipment.get("id"):
        # 验收回执必须针对替班工作的原装备，不能顺手把备用装备改成可用。
        if shift.get("backup_equipment_id") == equipment.get("id"):
            return _result(False, "验收回执应针对原装备，不能用于替班备用装备", shift)
        shift = None

    _apply_acceptance(equipment, shift, receipt_no, result, operator)
    passed = result not in FAIL_RESULTS
    if shift is None:
        return _result(
            True,
            f"装备 {equipment_code(equipment)} 验收{'合格，已恢复领用资格' if passed else '不合格，仍待维修'}",
            None,
            equipment=equipment,
            affected_shifts=[],
        )

    decision = _build_decision(shift)
    if passed:
        message = (
            f"装备 {equipment_code(equipment)} 验收合格，已恢复领用资格；"
            f"当前{'可按原装备出勤' if shift.get('original_available') else '仍不能出勤'}"
        )
    else:
        message = f"装备 {equipment_code(equipment)} 验收不合格，仍待维修，不能出勤"
    return _result(
        True,
        message,
        shift,
        equipment=equipment,
        decision=decision,
    )


def _release_backup_equipment(shift: dict[str, Any], operator: str, reason: str) -> dict[str, Any] | None:
    backup_id = shift.get("backup_equipment_id")
    if backup_id is None or shift.get("backup_status") == "已收回":
        return None
    backup = _equipment_by_id(int(backup_id))
    if backup is not None:
        # 未投入出勤，名额收回后恢复库存与领用资格。
        backup["status"] = "在库"
        backup["领用资格"] = True
        backup.pop("领用替班ID", None)
        backup["归还时间"] = _now()
    _set_credential_status(shift, int(backup_id), "已收回", reason)
    shift["backup_status"] = "已收回"
    shift["backup_released"] = True
    shift["backup_delivered"] = False
    shift["released_at"] = _now()
    _event(shift, "收回备用名额", f"备用装备 {shift.get('backup_equipment_code')} {reason}", operator)
    _recompute_status(shift)
    return backup


def release_backup(shift_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """库管收回尚未使用/未交付的备用名额。"""
    payload = payload or {}
    shift = shift_store.find(shift_id)
    if shift is None:
        return _result(False, f"替班工作 {shift_id} 不存在")
    if shift.get("actual_equipment_id") is not None and shift.get("patrol_settled"):
        return _result(False, f"替班工作#{shift_id} 已完成出勤，不能收回已兑现的装备", shift)
    if not shift.get("backup_equipment_id") or shift.get("backup_status") == "已收回":
        return _result(
            True,
            f"替班工作#{shift_id} 没有待收回的备用名额",
            shift,
            duplicate=True,
            released=False,
        )
    if shift.get("actual_equipment_id") == shift.get("backup_equipment_id"):
        return _result(False, "备用装备已被选为实际出勤设备，不能收回名额", shift)

    operator = _text(_pick(payload, ("operator", "actor", "user", "库管", "操作人")))
    backup = _release_backup_equipment(shift, operator, "未送达或未使用，库管收回名额")
    return _result(
        True,
        f"已收回备用装备 {shift.get('backup_equipment_code')} 的未用名额，装备恢复在库",
        shift,
        released=True,
        backup=backup,
    )


def confirm_handover(shift_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """领队确认交接：在原装备与备用装备之间选择一台实际出勤设备。"""
    payload = payload or {}
    shift = shift_store.find(shift_id)
    if shift is None:
        return _result(False, f"替班工作 {shift_id} 不存在")
    if shift.get("status") == "已完成":
        credential = _active_credential(shift)
        return _result(
            True,
            f"替班工作#{shift_id} 已完成出勤，实际出勤装备为 {shift.get('actual_equipment_code')}",
            shift,
            duplicate=True,
            credential=credential,
        )
    if shift.get("status") == "已关闭":
        return _result(False, f"替班工作#{shift_id} 已关闭，不能交接", shift)

    actor_team = _actor_team(payload, shift)
    if actor_team and actor_team != shift.get("team"):
        _event(shift, "拒绝交接", f"{actor_team}不是该巡护路段的责任班组，拒绝交接替换装备")
        return _result(
            False,
            f"仅实际负责该巡护路段的{shift.get('team')}可以交接装备，{actor_team}无权拿走待交接设备",
            shift,
            rejected=True,
            unauthorized=True,
        )

    original = _equipment_by_id(shift.get("original_equipment_id"))
    backup = _equipment_by_id(shift.get("backup_equipment_id"))

    choice = _text(_pick(payload, ("choice", "use", "selected", "选择", "装备选择"))).casefold()
    actual_ref = _pick(payload, ("actual_equipment_id", "actual_equipment_code", "实际出勤装备ID"))
    target: dict[str, Any] | None = None
    source = ""
    if actual_ref is not None:
        target = find_equipment(actual_ref)
        if target is None:
            return _result(False, "未找到要交接的实际出勤装备", shift)
        if target.get("id") == shift.get("original_equipment_id"):
            source = "original"
        elif target.get("id") == shift.get("backup_equipment_id"):
            source = "backup"
        else:
            return _result(False, "所选装备不属于本次替班工作，不能作为实际出勤设备", shift)
    elif choice in ("original", "原装备", "原装", "原设备", "original_equipment", "e1"):
        source = "original"
        target = original
    elif choice in ("backup", "备用", "备机", "替换装备", "replacement", "backup_equipment"):
        source = "backup"
        target = backup
    else:
        # 未显式选择时给出一条确定性的推荐，避免同一巡护兑现两台装备。
        if shift.get("original_available") and is_equipment_eligible(original):
            source = "original"
            target = original
        elif shift.get("backup_status") == "已签收" and backup is not None:
            source = "backup"
            target = backup
        else:
            return _result(
                False,
                "暂无已准备好交接的装备：原装备尚未验收合格，备用装备也尚未送达签收",
                shift,
                decision=_build_decision(shift),
            )

    if source == "original":
        if target is None:
            return _result(False, "原装备档案不存在，不能交接", shift)
        if not shift.get("original_available") or not is_equipment_eligible(target):
            return _result(
                False,
                f"原装备 {shift.get('original_equipment_code')} 仍为待维修，未收到验收合格回执，不能直接继续出勤",
                shift,
                decision=_build_decision(shift),
            )
    else:
        if target is None or not shift.get("backup_equipment_id"):
            return _result(False, "替班工作没有签出备用装备，不能按备机交接", shift)
        if shift.get("backup_status") == "已收回":
            return _result(False, f"备用装备 {shift.get('backup_equipment_code')} 名额已收回，不能交接", shift)
        if shift.get("backup_status") != "已签收" or not shift.get("backup_delivered"):
            return _result(
                False,
                f"备用装备 {shift.get('backup_equipment_code')} 尚未送达并由{shift.get('team')}签收，不能记入巡护任务",
                shift,
                decision=_build_decision(shift),
            )

    if shift.get("actual_equipment_id") is not None and int(shift["actual_equipment_id"]) != int(target["id"]):
        return _result(
            False,
            f"同一巡护只兑现一台实际出勤设备，替班工作#{shift['id']}已交接{shift.get('actual_equipment_code')}",
            shift,
        )

    operator = _text(_pick(payload, ("operator", "actor", "user", "领队", "操作人")))
    receipt_no = _text(_pick(payload, (
        "handover_receipt", "receipt_no", "receipt", "交接回执号",
    ))) or f"HO-{shift_id:04d}"

    if source == "backup" and backup is not None:
        # 送达签收但尚未出勤，状态仍为已领用；提交出勤时才转为使用中。
        backup["领用资格"] = False
        credential = _set_credential_status(shift, int(backup["id"]), "待出勤", "备机送达并交接")
        if credential is None:
            credential = _create_credential(shift, backup, "待出勤", "备机交接")
    else:
        assert target is not None
        target["status"] = "已领用"
        target["领用资格"] = False
        target["领用替班ID"] = shift_id
        target["领用时间"] = _now()
        credential = _set_credential_status(shift, int(target["id"]), "待出勤", "原装备验收后继续出勤")
        if credential is None:
            credential = _create_credential(shift, target, "待出勤", "原装备验收后继续出勤")

    released_backup: dict[str, Any] | None = None
    if source == "original":
        # 原装备已验收合格，尚未送达/未使用的备用名额由库管一并收回。
        if shift.get("backup_status") == "待送达":
            released_backup = _release_backup_equipment(shift, operator, "原装备验收合格，改为原装备出勤")
        elif shift.get("backup_status") == "已签收":
            released_backup = _release_backup_equipment(shift, operator, "原装备验收合格，已送达备机退回库房")

    shift.update({
        "actual_equipment_id": target.get("id") if target else None,
        "actual_equipment_code": equipment_code(target),
        "actual_equipment_name": _equipment_name(target),
        "equipment_source": "原装备" if source == "original" else "备用装备",
        "handover_status": "已交接",
        "handover_receipt": receipt_no,
        "handover_at": _now(),
        "credential_id": credential["id"] if credential else None,
        "status": "待出勤",
    })
    _event(
        shift,
        "交接确认",
        f"按交接回执 {receipt_no} 交付{shift['equipment_source']} {shift['actual_equipment_code']}",
        operator,
    )
    message = (
        f"已按交接回执 {receipt_no} 确认{shift['equipment_source']} "
        f"{shift['actual_equipment_code']} 出勤"
    )
    if released_backup is not None:
        message += f"；备用装备 {shift['backup_equipment_code']} 未用名额已收回"
    return _result(
        True,
        message,
        shift,
        credential=credential,
        released_backup=released_backup,
        decision=_build_decision(shift),
    )


def _apply_log_snapshot(shift: dict[str, Any], credential: dict[str, Any]) -> dict[str, Any] | None:
    patrol_id = shift.get("patrol_id")
    if patrol_id is None:
        return None
    patrol = store.find("patrol_record", int(patrol_id))
    if patrol is None:
        return None
    existing_credential = _text(patrol.get("领用凭据号"))
    if existing_credential and existing_credential != credential.get("id"):
        # 已完成出勤的日志保持原有领用凭据，不被后续流程改写。
        return patrol
    target = _equipment_by_id(shift.get("actual_equipment_id"))
    if target is None:
        return patrol
    patrol["替班工作ID"] = shift.get("id")
    patrol["实际出勤装备ID"] = target.get("id")
    patrol["实际出勤装备编号"] = equipment_code(target)
    patrol["实际出勤装备名称"] = _equipment_name(target)
    patrol["出勤装备来源"] = shift.get("equipment_source")
    patrol["领用凭据号"] = credential.get("id")
    patrol["交接回执号"] = shift.get("handover_receipt")
    return patrol


def submit_attendance(shift_id: int, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """提交出勤：消费替班领用，把唯一一台实际出勤设备固化到巡护日志。"""
    payload = payload or {}
    shift = shift_store.find(shift_id)
    if shift is None:
        return _result(False, f"替班工作 {shift_id} 不存在")

    if shift.get("status") == "已完成":
        credential = _active_credential(shift)
        patrol = _apply_log_snapshot(shift, credential) if credential else None
        return _result(
            True,
            f"替班工作#{shift_id} 已完成出勤，实际出勤装备为 {shift.get('actual_equipment_code')}，领用凭据 {shift.get('credential_id')}",
            shift,
            duplicate=True,
            credential=credential,
            patrol=patrol,
        )
    if shift.get("status") == "已关闭":
        return _result(False, f"替班工作#{shift_id} 已关闭，不能出勤", shift)

    actual_ref = _pick(payload, ("actual_equipment_id", "actual_equipment_code", "实际出勤装备ID"))
    if shift.get("handover_status") != "已交接":
        if actual_ref is not None or _pick(payload, ("choice", "use", "选择")):
            handover = confirm_handover(shift_id, payload)
            if not handover.get("ok"):
                return handover
            shift = handover.get("entry") or shift
        else:
            return _result(
                False,
                "装备交接尚未确认，不能提交巡护日志；请先在原装备与备用装备之间确认实际出勤设备",
                shift,
                decision=_build_decision(shift),
            )

    actual = _equipment_by_id(shift.get("actual_equipment_id"))
    if actual is None:
        return _result(False, "实际出勤装备档案不存在，不能提交日志", shift)
    if shift.get("equipment_source") == "备用装备" and (
        shift.get("backup_status") != "已签收" or not shift.get("backup_delivered")
    ):
        return _result(False, "备用装备尚未送达签收，不能记入巡护任务", shift)

    # 同一巡护只兑现一台：已有其他已完成凭据时沿用原凭据，不覆盖日志。
    patrol_id = shift.get("patrol_id")
    if patrol_id is not None:
        patrol = store.find("patrol_record", int(patrol_id))
        existing_credential = _text(patrol.get("领用凭据号")) if patrol else ""
        if existing_credential and existing_credential != shift.get("credential_id"):
            return _result(
                False,
                f"该巡护已完成出勤并保留原领用凭据 {existing_credential}，同一巡护只兑现一台实际出勤设备",
                shift,
                duplicate=True,
                existing_credential=existing_credential,
            )

    credential = _active_credential(shift)
    if credential is None:
        credential = _create_credential(shift, actual, "待出勤", "出勤交接")
    credential["status"] = "已使用"
    credential["updated_at"] = _now()
    actual["status"] = "使用中"
    actual["领用资格"] = False
    actual["使用替班ID"] = shift_id
    actual["出勤时间"] = _now()

    shift["status"] = "已完成"
    shift["patrol_settled"] = True
    shift["completed_at"] = _now()
    shift["credential_id"] = credential["id"]

    patrol = _apply_log_snapshot(shift, credential)
    if patrol is not None and patrol.get("status") == "待填写":
        patrol["status"] = "已填写"
        patrol["pending"] = True

    _event(
        shift,
        "提交出勤",
        f"巡护日志消费领用凭据 {credential['id']}，实际出勤装备为 {shift['actual_equipment_code']}",
        _text(_pick(payload, ("operator", "actor", "user", "操作人"))),
    )
    return _result(
        True,
        f"出勤已提交，实际出勤装备 {shift['actual_equipment_code']}，领用凭据 {credential['id']}",
        shift,
        credential=credential,
        patrol=patrol,
        log=patrol,
    )


def consume_patrol_shift(
    patrol_id: int,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """供巡护日志「提交日志」动作调用；没有替班工作时返回 None。"""
    shift = shift_store.find_by_patrol(patrol_id)
    if shift is None:
        return None
    return submit_attendance(int(shift["id"]), payload)


# ---------------------------------------------------------------------------
# 查询与决策
# ---------------------------------------------------------------------------


def _build_decision(shift: dict[str, Any]) -> dict[str, Any]:
    original = _equipment_by_id(shift.get("original_equipment_id"))
    backup = _equipment_by_id(shift.get("backup_equipment_id"))
    original_ready = bool(shift.get("original_available")) and is_equipment_eligible(original)
    backup_assigned = shift.get("backup_equipment_id") is not None and shift.get("backup_status") != "已收回"
    backup_delivered = bool(shift.get("backup_delivered")) and shift.get("backup_status") == "已签收"
    handover_done = shift.get("handover_status") == "已交接"

    options: list[dict[str, Any]] = [
        {
            "source": "original",
            "equipment_id": shift.get("original_equipment_id"),
            "equipment_code": shift.get("original_equipment_code"),
            "ready": original_ready,
            "reason": "" if original_ready else "待维修，尚未收到验收合格回执",
        },
        {
            "source": "backup",
            "equipment_id": shift.get("backup_equipment_id"),
            "equipment_code": shift.get("backup_equipment_code"),
            "ready": backup_delivered,
            "reason": (
                "尚未签出" if not backup_assigned
                else "" if backup_delivered
                else "已签出但尚未送达/签收，不能记入任务"
            ),
        },
    ]

    recommendation: str | None = None
    if original_ready:
        recommendation = "original"
    elif backup_delivered:
        recommendation = "backup"

    if handover_done:
        message = (
            f"已确认{shift.get('equipment_source')} {shift.get('actual_equipment_code')} 出勤，"
            f"等待提交巡护日志"
            if shift.get("status") != "已完成"
            else f"已完成出勤，实际使用 {shift.get('actual_equipment_code')}，凭据 {shift.get('credential_id')}"
        )
    elif original_ready and backup_delivered:
        message = (
            f"原装备 {shift.get('original_equipment_code')} 已验收合格，备用装备 "
            f"{shift.get('backup_equipment_code')} 也已送达；两套安排均可行，请领队选择一台，"
            "同一巡护只兑现一台实际出勤设备"
        )
    elif original_ready and backup_assigned:
        message = (
            f"原装备 {shift.get('original_equipment_code')} 已验收合格，可按原装备上路；备用装备 "
            f"{shift.get('backup_equipment_code')} 尚未送达，库管可收回未用名额"
        )
    elif original_ready:
        message = f"原装备 {shift.get('original_equipment_code')} 已验收合格，可按原装备上路"
    elif backup_delivered:
        message = (
            f"原装备仍待维修，备用装备 {shift.get('backup_equipment_code')} 已送达签收，应收备机出勤"
        )
    elif backup_assigned:
        message = (
            f"原装备仍待维修，备用装备 {shift.get('backup_equipment_code')} 已签出但尚未送达，"
            "不能出勤，请等待送达签收"
        )
    else:
        message = "原装备待维修，尚未安排备用装备，暂不能出勤"

    return {
        "shift_id": shift.get("id"),
        "status": shift.get("status"),
        "team": shift.get("team"),
        "can_use_original": original_ready,
        "can_use_backup": backup_delivered,
        "original_available": original_ready,
        "backup_assigned": backup_assigned,
        "backup_delivered": backup_delivered,
        "backup_pending_delivery": bool(backup_assigned and not backup_delivered),
        "warehouse_can_reclaim": bool(backup_assigned and not backup_delivered and not handover_done),
        "handover_done": handover_done,
        "actual_equipment_id": shift.get("actual_equipment_id"),
        "actual_equipment_code": shift.get("actual_equipment_code"),
        "recommendation": recommendation,
        "options": options,
        "message": message,
    }


def get_decision(shift_id: int) -> dict[str, Any]:
    shift = shift_store.find(shift_id)
    if shift is None:
        return _result(False, f"替班工作 {shift_id} 不存在")
    return _result(True, "替班交接建议已生成", shift, decision=_build_decision(shift))


def list_shifts(
    *,
    status: str | None = None,
    patrol_id: int | None = None,
    team: str | None = None,
) -> list[dict[str, Any]]:
    shifts = list(shift_store.shifts())
    if status:
        shifts = [shift for shift in shifts if shift.get("status") == status]
    if patrol_id is not None:
        shifts = [shift for shift in shifts if int(shift.get("patrol_id") or 0) == int(patrol_id)]
    if team:
        shifts = [shift for shift in shifts if shift.get("team") == team]
    return shifts


def get_shift(shift_id: int) -> dict[str, Any] | None:
    return shift_store.find(shift_id)


def get_shift_by_patrol(patrol_id: int) -> dict[str, Any] | None:
    return shift_store.find_by_patrol(patrol_id)


def patrol_equipment(patrol_id: int) -> dict[str, Any] | None:
    """查询巡护日志实际使用的装备与仍保留的领用凭据。"""
    patrol = store.find("patrol_record", patrol_id)
    if patrol is None:
        return None
    shift = shift_store.find_by_patrol(patrol_id, include_closed=True)
    credential = None
    credential_id = _text(patrol.get("领用凭据号"))
    if credential_id:
        for item in shift_store.credentials():
            if item.get("id") == credential_id:
                credential = item
                break
    return {
        "patrol_id": patrol_id,
        "patrol": patrol,
        "shift": shift,
        "actual_equipment_id": patrol.get("实际出勤装备ID"),
        "actual_equipment_code": patrol.get("实际出勤装备编号"),
        "equipment_source": patrol.get("出勤装备来源"),
        "credential_id": credential_id,
        "credential": credential,
        "handover_receipt": patrol.get("交接回执号"),
        "decision": _build_decision(shift) if shift else None,
    }


def snapshot_summary() -> dict[str, Any]:
    """给概览/质量面板使用的替班工作统计。"""
    shifts = shift_store.shifts()
    return {
        "count": len(shifts),
        "by_status": {
            status: sum(1 for shift in shifts if shift.get("status") == status)
            for status in (*ACTIVE_STATUSES, *FINAL_STATUSES)
        },
        "pending_handover": sum(
            1 for shift in shifts if shift.get("status") in ("待选择", "待交接")
        ),
        "completed": sum(1 for shift in shifts if shift.get("status") == "已完成"),
        "credentials": len(shift_store.credentials()),
    }
