"""巡护替班领用链路的 HTTP 契约测试。

不依赖第三方测试库：直接用标准库启动 uvicorn 并请求真实接口。
每个用例自建装备，避免共享内存数据导致用例互相影响。

运行：cd backend && .venv/bin/python -m unittest tests.test_patrol_shift_api -v
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class PatrolShiftApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [str(ROOT / ".venv" / "bin" / "uvicorn"), "app.main:app",
             "--host", "127.0.0.1", "--port", str(cls.port)],
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(100):
            try:
                with urllib.request.urlopen(f"{cls.base}/api/health", timeout=1):
                    return
            except Exception:
                time.sleep(0.05)
        cls.proc.terminate()
        raise RuntimeError("后端未在预期时间内启动")

    @classmethod
    def tearDownClass(cls) -> None:
        cls.proc.terminate()
        cls.proc.wait(timeout=5)

    def call(self, method: str, path: str, payload: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            f"{self.base}{path}", data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            return error.code, json.load(error)

    def create_equipment(self, code: str) -> dict:
        status, result = self.call("POST", "/api/equipment_mgmt", {
            "values": {
                "装备编号": code,
                "装备名称": f"测试装备{code}",
                "装备类型": "巡护装备",
                "购入日期": "2026-01-01",
                "使用状态": "在库",
            },
        })
        self.assertEqual(status, 200)
        return result["entry"]

    def create_patrol(self, route: str, team: str) -> dict:
        values = {"巡护路线": route, "巡护人员": team, "发现情况": "正常"}
        status, result = self.call("POST", "/api/patrol_record", {"values": values})
        self.assertEqual(status, 200, result)
        entry = result["entry"]
        entry["责任班组"] = team
        return entry

    def test_full_flow_original_returned_before_pickup(self):
        """甲班报修 E1 并签出 E2，领取前 E1 验收合格，按交接回执按原装备出勤。"""
        patrol = self.create_patrol("测试路线-原装备返回", "甲班")
        original = self.create_equipment("E1-TEST")
        backup = self.create_equipment("E2-TEST")

        status, report = self.call("POST", "/api/patrol-shift", {
            "patrol_id": patrol["id"], "equipment_id": original["id"], "team": "甲班"})
        self.assertEqual(status, 200)
        shift_id = report["entry"]["id"]

        # 待维修装备不能继续出勤。
        status, denied_use = self.call(
            "POST", f"/api/equipment_mgmt/{original['id']}/actions", {"action": "确认领用"})
        self.assertEqual(status, 200)
        self.assertFalse(denied_use["ok"])

        # 重复报修不新建工作。
        _, duplicate = self.call("POST", "/api/patrol-shift", {
            "patrol_id": patrol["id"], "equipment_id": original["id"], "team": "甲班"})
        self.assertTrue(duplicate["duplicate"])

        status, checkout = self.call(
            "POST", f"/api/patrol-shift/{shift_id}/checkout-backup",
            {"backup_equipment_id": backup["id"]})
        self.assertEqual(status, 200)
        self.assertFalse(checkout["entry"]["backup_delivered"])

        # 未获授权的乙班不能签收/拿走待交接设备。
        status, denied = self.call(
            "POST", f"/api/patrol-shift/{shift_id}/sign-replacement", {"team": "乙班"})
        self.assertEqual(status, 400)
        self.assertIn("无权", denied["detail"])

        status, accepted = self.call(
            "POST", "/api/patrol-shift/acceptance",
            {"equipment_id": original["id"], "receipt_no": "ACC-1", "result": "合格"})
        self.assertEqual(status, 200)
        self.assertTrue(accepted["decision"]["can_use_original"])
        self.assertTrue(accepted["decision"]["warehouse_can_reclaim"])

        status, handover = self.call(
            "POST", f"/api/patrol-shift/{shift_id}/handover",
            {"team": "甲班", "choice": "original", "handover_receipt": "HO-1"})
        self.assertEqual(status, 200)

        status, attendance = self.call(
            "POST", f"/api/patrol-shift/{shift_id}/attendance", {})
        self.assertEqual(status, 200)
        self.assertEqual(attendance["patrol"]["实际出勤装备编号"], "E1-TEST")

        status, lookup = self.call(
            "GET", f"/api/patrol-shift/patrol/{patrol['id']}/equipment")
        self.assertEqual(status, 200)
        self.assertEqual(lookup["actual_equipment_code"], "E1-TEST")
        self.assertEqual(lookup["credential"]["status"], "已使用")
        self.assertEqual(lookup["credential"]["equipment_code"], "E1-TEST")

        # 备用名额已收回，装备回到在库。
        status, backup_after = self.call("GET", f"/api/equipment_mgmt/{backup['id']}")
        self.assertEqual(backup_after["status"], "在库")

        # 巡护日志的动作流仍能查到实际使用设备与凭据。
        status, review = self.call(
            "POST", f"/api/patrol_record/{patrol['id']}/actions", {"action": "审阅通过"})
        self.assertEqual(status, 200)
        self.assertEqual(review["entry"]["实际出勤装备编号"], "E1-TEST")
        self.assertEqual(review["entry"]["领用凭据号"], attendance["credential"]["id"])

    def test_backup_flow_and_undelivered_guard(self):
        """备机未送达不能记入任务；送达签收后按备机完成出勤。"""
        patrol = self.create_patrol("测试路线-备机送达", "乙班")
        original = self.create_equipment("E3-TEST")
        backup = self.create_equipment("E4-TEST")

        _, report = self.call("POST", "/api/patrol-shift", {
            "patrol_id": patrol["id"], "equipment_id": original["id"], "team": "乙班"})
        shift_id = report["entry"]["id"]
        self.call("POST", f"/api/patrol-shift/{shift_id}/checkout-backup",
                  {"backup_equipment_id": backup["id"]})

        status, rejected = self.call(
            "POST", f"/api/patrol-shift/{shift_id}/attendance", {"choice": "backup"})
        self.assertEqual(status, 400)
        self.assertIn("尚未送达", rejected["detail"])

        self.call("POST", f"/api/patrol-shift/{shift_id}/sign-replacement", {"team": "乙班"})
        self.call("POST", f"/api/patrol-shift/{shift_id}/handover",
                  {"team": "乙班", "choice": "backup", "handover_receipt": "HO-B"})
        status, attendance = self.call(
            "POST", f"/api/patrol-shift/{shift_id}/attendance", {})
        self.assertEqual(status, 200)
        self.assertEqual(attendance["patrol"]["实际出勤装备编号"], "E4-TEST")
        self.assertEqual(attendance["patrol"]["出勤装备来源"], "备用装备")


if __name__ == "__main__":
    unittest.main(verbosity=2)
