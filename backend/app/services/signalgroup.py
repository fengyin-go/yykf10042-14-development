"""信号复测组单领域服务：通信检查批量送测的受理、检测台领取与等待原因。

组单条目由通信检查批量送测或领取检测台生成；受理时凭组单把信号测试
批量放入待测清单，来源撤回、重复领取等规则集中在 services.retest。
"""
from __future__ import annotations

from typing import Any

from app.services import retest
from app.services.base import BaseModuleService
from app.store import store

EDIT_MODULES = [retest.GROUP_MODULE, retest.CHECK_MODULE, retest.TEST_MODULE, retest.BENCH_MODULE]


class SignalGroupService(BaseModuleService):
    MODULE = "signalgroup"
    ENTITY = "信号复测组单"
    OPERATION_TERM = "受理登记"
    ACTION_HOLD = None
    LIST_FIELDS = ["组单号", "原检查号", "通信设备", "检测台", "台位占用", "送测人", "等待原因", "附注"]
    REQUIRED_FIELDS = ["组单号", "原检查号", "通信设备"]
    STATUS_ORDER = ["待受理", "已受理", "已办结", "已撤销"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        inspection_no = str(values.get("原检查号") or "").strip()
        if inspection_no and retest.active_item(inspection_no) is not None:
            return None, [f"检查{inspection_no}已有办理中的复测条目，同一检查只能有一张在办理"]
        entry, errors = super()._create_entry(values)
        if entry is None:
            return None, errors
        if not str(entry.get("组单号") or "").strip():
            entry["组单号"] = retest.next_group_no()
        # 手工登记的条目不直接占台，台位由受理或领取动作统一分配。
        entry["检测台"] = ""
        entry["台位占用"] = ""
        entry["等待原因"] = ""
        return entry, []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "受理登记":
            with store.edit_many(EDIT_MODULES):
                item = store.find(self.MODULE, entry_id)
                if item is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                return retest.accept_item(item)
        return super().run_action(entry_id, action, values)

    def claim_bench(
        self,
        inspection_no: str,
        device: str = "",
        bench: str | None = None,
        operator: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        """按原检查号领取检测台。

        已有办理中条目的检查重复领取时返回既有登记（含已占台位），
        不会因为回复丢失重试而占第二个台位；台位不足时条目留下等待原因。
        """
        inspection_no = inspection_no.strip()
        if not inspection_no:
            return None, "缺少原检查号，无法领取检测台"
        with store.edit_many(EDIT_MODULES):
            source = retest.find_commcheck(inspection_no)
            if source is None:
                return None, f"原检查{inspection_no}不存在"
            if source.get("status") == "已撤回":
                return None, f"原检查{inspection_no}已撤回，不得生成新测试"
            if source.get("status") != "已确认":
                return None, f"原检查{inspection_no}未确认，暂无送测资格"
            item = retest.active_item(inspection_no)
            if item is not None:
                if item.get("检测台"):
                    return item, f"检查{inspection_no}已领取检测台{item['检测台']}，重复领取按原台位返回"
                free = retest.free_bench(bench)
                if free is None:
                    item["等待原因"] = retest.wait_reason(bench)
                    return item, f"检查{inspection_no}未领到检测台：{item['等待原因']}"
                retest.occupy_bench(free, inspection_no, str(item.get("组单号") or ""))
                item["检测台"] = str(free.get("台位编号") or "")
                item["台位占用"] = "占用中"
                item["等待原因"] = ""
                return item, f"检查{inspection_no}已领取检测台{item['检测台']}"
            if retest.active_test(inspection_no) is not None:
                return None, f"检查{inspection_no}已有办理中的复测，同一检查只能有一张在办理"
            item = retest.create_item(
                retest.next_group_no(), source, operator, preferred_bench=bench, device=device
            )
            if item.get("检测台"):
                return item, f"检查{inspection_no}已领取检测台{item['检测台']}"
            return item, f"检查{inspection_no}未领到检测台：{item['等待原因']}"
