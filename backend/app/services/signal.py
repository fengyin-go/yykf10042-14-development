"""信号测试领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

凭信号复测组单生成的待测清单落在本模块；确认信号时把结论回写到
原通信检查待办，一次结论只结清它所测的那一次检查。
"""
from __future__ import annotations

from typing import Any

from app.services import retest
from app.services.base import BaseModuleService
from app.store import store

EDIT_MODULES = [retest.TEST_MODULE, retest.CHECK_MODULE, retest.GROUP_MODULE, retest.BENCH_MODULE]
RESULT_FIELDS = ("测试时间", "信号频率", "信号强度", "通信协议")


class SignalService(BaseModuleService):
    MODULE = "signal"
    ENTITY = "信号测试"
    OPERATION_TERM = "确认信号"
    ACTION_HOLD = None
    LIST_FIELDS = ["测试时间", "信号频率", "信号强度", "通信协议", "通信设备", "原检查号", "检测台", "登记编号", "负责人", "附注"]
    REQUIRED_FIELDS = ["测试时间", "信号频率", "信号强度"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认信号": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        inspection_no = str(values.get("原检查号") or "").strip()
        if inspection_no and retest.active_test(inspection_no) is not None:
            return None, [f"检查{inspection_no}已有办理中的信号测试，同一检查只能有一张在办理"]
        entry, errors = super()._create_entry(values)
        if entry is not None and not str(entry.get("登记编号") or "").strip():
            entry["登记编号"] = f"SIGN-{entry['id']:04d}"
        return entry, errors

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "确认信号":
            with store.edit_many(EDIT_MODULES):
                return self._confirm(entry_id, values or {})
        return super().run_action(entry_id, action, values)

    def _confirm(
        self, entry_id: int, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") == "已确认":
            return entry, f"{self.ENTITY} {entry_id} 已确认，结论不重复回写"
        for field in RESULT_FIELDS:
            value = values.get(field)
            if value not in (None, ""):
                entry[field] = value
        if not str(entry.get("信号强度") or "").strip():
            return None, "缺少信号强度，无法办结"
        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        inspection_no = str(entry.get("原检查号") or "")
        if inspection_no:
            retest.settle_inspection(inspection_no, f"信号复测 {entry['信号强度']}")
            return entry, f"信号测试已确认，结论{entry['信号强度']}已回写原检查{inspection_no}"
        return entry, "信号测试已确认"
