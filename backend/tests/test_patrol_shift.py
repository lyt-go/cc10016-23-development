"""巡护替班领用链路测试。

覆盖报修排班、备用签出/签收、验收回执、交接选择与巡护日志消费：
  - 待维修装备没有领用资格，验收合格后才恢复
  - 备用装备未送达不能记入任务，未授权班组不能签收/拿走
  - 迟到验收回执与已签出备机并存时，领队可二选一，库管能收回名额
  - 重复报修只保留一个有效替班工作，同一巡护只兑现一台实际出勤设备
  - 已完成出勤的日志保持原领用凭据，仍能查到实际使用的那台设备

运行：cd backend && .venv/bin/python -m unittest tests.test_patrol_shift -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import patrol_shift, service_for  # noqa: E402
from app.store import store  # noqa: E402


def reset_world() -> None:
    store.reset()
    patrol_shift.shift_store.reset()


class PatrolShiftTestBase(unittest.TestCase):
    def setUp(self) -> None:
        reset_world()

    def repair(self, patrol_id: int = 1, equipment: str = "EQ-0001", team: str = "甲班") -> dict:
        result = patrol_shift.report_repair(
            {"patrol_id": patrol_id, "equipment_id": equipment, "team": team})
        self.assertTrue(result["ok"], result["message"])
        return result

    def equipment(self, equipment_id: int) -> dict:
        return store.find("equipment_mgmt", equipment_id)


class TestRepairAndEligibility(PatrolShiftTestBase):
    def test_repair_marks_equipment_pending_and_blocks_usage(self):
        result = self.repair()
        shift = result["entry"]
        self.assertEqual(shift["status"], "待安排")
        self.assertEqual(self.equipment(1)["status"], "待维修")
        self.assertFalse(self.equipment(1)["领用资格"])

        service = service_for("equipment_mgmt")
        entry, message = service.run_action(1, "确认领用")
        self.assertIsNone(entry)
        self.assertIn("验收合格", message)

    def test_pending_equipment_cannot_be_handed_over_as_original(self):
        shift_id = self.repair()["entry"]["id"]
        result = patrol_shift.confirm_handover(shift_id, {"team": "甲班", "choice": "original"})
        self.assertFalse(result["ok"])
        self.assertIn("待维修", result["message"])

    def test_acceptance_restores_eligibility(self):
        shift_id = self.repair()["entry"]["id"]
        result = patrol_shift.record_acceptance(
            {"equipment_id": 1, "receipt_no": "ACC-1", "result": "合格"})
        self.assertTrue(result["ok"])
        self.assertEqual(self.equipment(1)["status"], "在库")
        self.assertTrue(self.equipment(1)["领用资格"])

        handover = patrol_shift.confirm_handover(
            shift_id, {"team": "甲班", "choice": "original", "handover_receipt": "HO-1"})
        self.assertTrue(handover["ok"])

    def test_failed_acceptance_keeps_equipment_pending(self):
        self.repair()
        result = patrol_shift.record_acceptance(
            {"equipment_id": 1, "receipt_no": "ACC-BAD", "result": "不合格"})
        self.assertTrue(result["ok"])
        self.assertEqual(self.equipment(1)["status"], "待维修")
        self.assertFalse(self.equipment(1)["领用资格"])
        self.assertFalse(result["decision"]["can_use_original"])

    def test_duplicate_repair_keeps_single_active_work(self):
        first = self.repair()
        second = self.repair()
        self.assertTrue(second["ok"])
        self.assertTrue(second.get("duplicate"))
        self.assertEqual(first["entry"]["id"], second["entry"]["id"])
        self.assertEqual(len(patrol_shift.shift_store.shifts()), 1)

    def test_repair_for_other_patrol_with_same_equipment_is_rejected(self):
        self.repair(patrol_id=1)
        result = patrol_shift.report_repair(
            {"patrol_id": 2, "equipment_id": "EQ-0001", "team": "巡护2班"})
        self.assertFalse(result["ok"])
        self.assertEqual(len(patrol_shift.shift_store.shifts()), 1)


class TestBackupDelivery(PatrolShiftTestBase):
    def test_backup_pending_delivery_not_recorded_in_patrol(self):
        shift_id = self.repair()["entry"]["id"]
        checkout = patrol_shift.checkout_backup(
            shift_id, {"backup_equipment_id": "EQ-0002"})
        self.assertTrue(checkout["ok"])
        self.assertEqual(checkout["entry"]["status"], "待送达")
        self.assertEqual(self.equipment(2)["status"], "已领用")

        # 未送达前不能把备机当作实际出勤设备。
        submit = patrol_shift.submit_attendance(shift_id, {"choice": "backup"})
        self.assertFalse(submit["ok"])
        self.assertIn("尚未送达", submit["message"])
        self.assertIsNone(store.find("patrol_record", 1).get("实际出勤装备编号"))

    def test_only_responsible_team_can_sign(self):
        shift_id = self.repair()["entry"]["id"]
        patrol_shift.checkout_backup(shift_id, {"backup_equipment_id": "EQ-0002"})

        denied = patrol_shift.sign_replacement(shift_id, {"team": "乙班"})
        self.assertFalse(denied["ok"])
        self.assertTrue(denied.get("unauthorized"))
        self.assertFalse(patrol_shift.get_shift(shift_id)["backup_delivered"])

        allowed = patrol_shift.sign_replacement(shift_id, {"team": "甲班"})
        self.assertTrue(allowed["ok"])
        self.assertTrue(allowed["entry"]["backup_delivered"])

    def test_backup_flow_completes_with_backup_equipment(self):
        shift_id = self.repair()["entry"]["id"]
        patrol_shift.checkout_backup(shift_id, {"backup_equipment_id": "EQ-0002"})
        patrol_shift.sign_replacement(shift_id, {"team": "甲班"})

        handover = patrol_shift.confirm_handover(
            shift_id, {"team": "甲班", "choice": "backup", "handover_receipt": "HO-B"})
        self.assertTrue(handover["ok"])
        submit = patrol_shift.submit_attendance(shift_id, {})
        self.assertTrue(submit["ok"], submit["message"])

        patrol = store.find("patrol_record", 1)
        self.assertEqual(patrol["实际出勤装备编号"], "EQ-0002")
        self.assertEqual(patrol["出勤装备来源"], "备用装备")
        self.assertEqual(patrol["领用凭据号"], shift_id and submit["credential"]["id"])
        self.assertEqual(patrol["status"], "已填写")

        lookup = patrol_shift.patrol_equipment(1)
        self.assertEqual(lookup["actual_equipment_code"], "EQ-0002")
        self.assertEqual(lookup["credential"]["equipment_code"], "EQ-0002")


class TestLateAcceptance(PatrolShiftTestBase):
    def test_late_receipt_with_pending_backup_offers_both_arrangements(self):
        shift_id = self.repair()["entry"]["id"]
        patrol_shift.checkout_backup(shift_id, {"backup_equipment_id": "EQ-0002"})

        accepted = patrol_shift.record_acceptance(
            {"equipment_id": 1, "receipt_no": "ACC-LATE", "result": "合格"})
        self.assertTrue(accepted["ok"])
        decision = accepted["decision"]
        self.assertTrue(decision["can_use_original"])
        self.assertFalse(decision["can_use_backup"])
        self.assertTrue(decision["backup_pending_delivery"])
        self.assertTrue(decision["warehouse_can_reclaim"])
        self.assertIn("可按原装备上路", decision["message"])

        # 领队选择原装备：尚未送达的备机名额被收回，装备回到在库。
        handover = patrol_shift.confirm_handover(
            shift_id, {"team": "甲班", "choice": "original", "handover_receipt": "HO-1"})
        self.assertTrue(handover["ok"])
        self.assertEqual(handover["entry"]["backup_status"], "已收回")
        self.assertTrue(handover["entry"]["backup_released"])
        self.assertEqual(self.equipment(2)["status"], "在库")
        self.assertTrue(self.equipment(2)["领用资格"])

        submit = patrol_shift.submit_attendance(shift_id, {})
        self.assertTrue(submit["ok"])
        patrol = store.find("patrol_record", 1)
        self.assertEqual(patrol["实际出勤装备编号"], "EQ-0001")
        self.assertEqual(patrol["出勤装备来源"], "原装备")
        self.assertEqual(patrol["交接回执号"], "HO-1")

    def test_warehouse_can_reclaim_unused_backup_explicitly(self):
        shift_id = self.repair()["entry"]["id"]
        patrol_shift.checkout_backup(shift_id, {"backup_equipment_id": "EQ-0002"})
        released = patrol_shift.release_backup(shift_id, {"operator": "库管"})
        self.assertTrue(released["ok"])
        self.assertTrue(released["released"])
        self.assertEqual(self.equipment(2)["status"], "在库")
        # 名额收回后不能再按备机交接。
        handover = patrol_shift.confirm_handover(shift_id, {"team": "甲班", "choice": "backup"})
        self.assertFalse(handover["ok"])

    def test_two_feasible_arrangements_require_leader_choice(self):
        shift_id = self.repair()["entry"]["id"]
        patrol_shift.checkout_backup(shift_id, {"backup_equipment_id": "EQ-0002"})
        patrol_shift.sign_replacement(shift_id, {"team": "甲班"})
        result = patrol_shift.record_acceptance(
            {"equipment_id": 1, "receipt_no": "ACC-LATE", "result": "合格"})
        decision = result["decision"]
        self.assertTrue(decision["can_use_original"])
        self.assertTrue(decision["can_use_backup"])
        self.assertFalse(decision["warehouse_can_reclaim"])

        # 没有明确选择时不会擅自兑现任何一台。
        refused = patrol_shift.submit_attendance(shift_id, {})
        self.assertFalse(refused["ok"])
        self.assertIsNone(store.find("patrol_record", 1).get("实际出勤装备编号"))

        chosen = patrol_shift.confirm_handover(
            shift_id, {"team": "甲班", "choice": "original", "handover_receipt": "HO-2"})
        self.assertTrue(chosen["ok"])
        self.assertEqual(chosen["entry"]["backup_status"], "已收回")


class TestCompletedLogCredential(PatrolShiftTestBase):
    def _complete_with_original(self) -> int:
        shift_id = self.repair()["entry"]["id"]
        patrol_shift.record_acceptance(
            {"equipment_id": 1, "receipt_no": "ACC-1", "result": "合格"})
        patrol_shift.confirm_handover(
            shift_id, {"team": "甲班", "choice": "original", "handover_receipt": "HO-1"})
        submit = patrol_shift.submit_attendance(shift_id, {})
        self.assertTrue(submit["ok"])
        return shift_id

    def test_duplicate_submit_keeps_original_credential(self):
        shift_id = self._complete_with_original()
        patrol = store.find("patrol_record", 1)
        credential_id = patrol["领用凭据号"]
        result = patrol_shift.submit_attendance(shift_id, {})
        self.assertTrue(result["ok"])
        self.assertTrue(result.get("duplicate"))
        self.assertEqual(store.find("patrol_record", 1)["领用凭据号"], credential_id)

    def test_late_receipt_does_not_rewrite_completed_log(self):
        shift_id = self._complete_with_original()
        patrol = store.find("patrol_record", 1)
        credential_id = patrol["领用凭据号"]
        # 迟到的重复验收回执不能把已出勤装备改回在库，也不能改写日志凭据。
        patrol_shift.record_acceptance(
            {"equipment_id": 1, "receipt_no": "ACC-DUP", "result": "合格"})
        patrol_shift.submit_attendance(shift_id, {})
        self.assertEqual(store.find("patrol_record", 1)["领用凭据号"], credential_id)
        self.assertEqual(self.equipment(1)["status"], "使用中")
        self.assertFalse(self.equipment(1)["领用资格"])

    def test_patrol_log_action_consumes_shift(self):
        shift_id = self.repair()["entry"]["id"]
        patrol_shift.record_acceptance(
            {"equipment_id": 1, "receipt_no": "ACC-1", "result": "合格"})
        patrol_shift.confirm_handover(
            shift_id, {"team": "甲班", "choice": "original", "handover_receipt": "HO-1"})

        service = service_for("patrol_record")
        entry, message = service.run_action(1, "提交日志")
        self.assertIsNotNone(entry, message)
        self.assertEqual(entry["status"], "已填写")
        self.assertEqual(entry["实际出勤装备编号"], "EQ-0001")

        # 已归档日志再次审阅不会丢失凭据和实际装备。
        reviewed, _ = service.run_action(1, "审阅通过")
        self.assertEqual(reviewed["status"], "已审阅")
        self.assertEqual(reviewed["领用凭据号"], entry["领用凭据号"])

    def test_patrol_log_action_rejected_while_backup_undelivered(self):
        shift_id = self.repair()["entry"]["id"]
        patrol_shift.checkout_backup(shift_id, {"backup_equipment_id": "EQ-0002"})
        service = service_for("patrol_record")
        entry, message = service.run_action(1, "提交日志")
        self.assertIsNone(entry)
        self.assertIn("不能提交", message)
        self.assertEqual(store.find("patrol_record", 1)["status"], "待填写")


if __name__ == "__main__":
    unittest.main(verbosity=2)
