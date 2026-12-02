"""通信检查领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

批量送信号复测、撤回级联与重发复测涉及组单/检测台/信号测试多个模块，
统一在 services.retest 里按一份事务快照处理。
"""
from __future__ import annotations

from typing import Any

from app.services import retest
from app.services.base import BaseModuleService
from app.store import store

EDIT_MODULES = [retest.CHECK_MODULE, retest.GROUP_MODULE, retest.TEST_MODULE, retest.BENCH_MODULE]


class CommcheckService(BaseModuleService):
    MODULE = "commcheck"
    ENTITY = "通信检查"
    OPERATION_TERM = "确认通信"
    ACTION_HOLD = None
    LIST_FIELDS = ["检查时间", "通信设备", "信号质量", "数据传输率", "登记编号", "负责人", "附注", "复测结论"]
    REQUIRED_FIELDS = ["检查时间", "通信设备", "信号质量"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"确认通信": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, errors = super()._create_entry(values)
        if entry is not None and not str(entry.get("登记编号") or "").strip():
            entry["登记编号"] = f"COMM-{entry['id']:04d}"
        return entry, errors

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "重发复测":
            with store.edit_many(EDIT_MODULES):
                return self._resend_retest(entry_id)
        if action == "撤回记录":
            with store.edit_many(EDIT_MODULES):
                entry, message = self._run_action(entry_id, action, values)
                if entry is not None:
                    revoked = retest.revoke_pending_items(str(entry.get("登记编号") or ""))
                    if revoked:
                        message += f"，{revoked} 条复测预约已撤销并释放检测台"
                return entry, message
        return super().run_action(entry_id, action, values)

    def _resend_retest(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        """从通信检查的关联待办重发原组：只补未受理的，已受理的不重复生成。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        inspection_no = str(entry.get("登记编号") or "")
        groups = sorted(
            {
                str(row.get("组单号") or "")
                for row in store.rows(retest.GROUP_MODULE)
                if row.get("原检查号") == inspection_no
            }
        )
        if not groups:
            return None, f"检查{inspection_no}没有关联的复测组单"
        _, message = retest.resend_group(groups[-1])
        return entry, message

    def batch_retest(
        self, ids: list[int], operator: str = ""
    ) -> tuple[dict[str, Any] | None, str]:
        """把勾选的通信检查批量送信号复测，本轮生成一张信号复测组单。

        已确认且没有办理中复测的检查才会入组；已撤回、未确认或已有
        办理中复测的检查逐条跳过并在回执里说明。
        """
        with store.edit_many(EDIT_MODULES):
            group_no = retest.next_group_no()
            created: list[dict[str, Any]] = []
            skipped: list[str] = []
            for entry_id in ids:
                source = store.find(self.MODULE, entry_id)
                if source is None:
                    skipped.append(f"#{entry_id}不存在")
                    continue
                inspection_no = str(source.get("登记编号") or f"COMM-{entry_id:04d}")
                if source.get("status") == "已撤回":
                    skipped.append(f"{inspection_no}已撤回")
                    continue
                if source.get("status") != "已确认":
                    skipped.append(f"{inspection_no}未确认")
                    continue
                if (
                    retest.active_item(inspection_no) is not None
                    or retest.active_test(inspection_no) is not None
                ):
                    skipped.append(f"{inspection_no}已有办理中的复测")
                    continue
                created.append(retest.create_item(group_no, source, operator))
            if not created:
                reason = "、".join(skipped) if skipped else "未勾选任何检查"
                return None, f"没有可送测的检查：{reason}"
            message = f"组单{group_no}已生成{len(created)}项复测"
            if skipped:
                message += "，跳过：" + "、".join(skipped)
            summary = {
                "组单号": group_no,
                "生成": len(created),
                "跳过": skipped,
                "条目": [item["id"] for item in created],
            }
            return summary, message
