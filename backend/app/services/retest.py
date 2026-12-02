"""信号复测跨模块领域逻辑：组单条目、检测台占用与结论回写。

这里所有函数都假设调用方已经持有 ``store.edit_many`` 写事务，
只读写事务内快照，不自行开启新事务。规则集中在此，避免散到路由层：

- 信号测试按「设备 + 原检查号」对照，同一检查只能有一张仍在办理的复测；
- 来源检查已撤回时不得生成新测试，但组单条目保留并标明是哪一项撤了；
- 未办完的预约（待受理/已受理）占用检测台，撤回或办结后释放；
- 领取检测台按原检查号幂等，重复领取返回既有台位，不占第二个台位。
"""
from __future__ import annotations

from typing import Any

from app.store import store

# 组单条目仍在办理的状态（占用预约、可能还要生成或等待测试）。
ACTIVE_ITEM_STATUSES = ("待受理", "已受理")
# 信号测试仍在办理的状态（未出结论）。
ACTIVE_TEST_STATUSES = ("草稿", "待确认")

GROUP_MODULE = "signalgroup"
BENCH_MODULE = "bench"
TEST_MODULE = "signal"
CHECK_MODULE = "commcheck"


def find_commcheck(inspection_no: str) -> dict[str, Any] | None:
    """按登记编号（原检查号）找通信检查。"""
    return next(
        (row for row in store.rows(CHECK_MODULE) if row.get("登记编号") == inspection_no),
        None,
    )


def active_item(inspection_no: str) -> dict[str, Any] | None:
    """该检查仍在办理的组单条目（同一检查同时只保留一张）。"""
    return next(
        (
            row
            for row in store.rows(GROUP_MODULE)
            if row.get("原检查号") == inspection_no
            and row.get("status") in ACTIVE_ITEM_STATUSES
        ),
        None,
    )


def active_test(inspection_no: str) -> dict[str, Any] | None:
    """该检查仍在办理的信号测试。"""
    return next(
        (
            row
            for row in store.rows(TEST_MODULE)
            if row.get("原检查号") == inspection_no
            and row.get("status") in ACTIVE_TEST_STATUSES
        ),
        None,
    )


def free_bench(preferred: str | None = None) -> dict[str, Any] | None:
    """找空闲检测台；指定台位时只认那一台。"""
    benches = store.rows(BENCH_MODULE)
    if preferred:
        return next(
            (
                row
                for row in benches
                if row.get("台位编号") == preferred and row.get("状态") == "空闲"
            ),
            None,
        )
    return next((row for row in benches if row.get("状态") == "空闲"), None)


def occupy_bench(bench: dict[str, Any], inspection_no: str, group_no: str) -> None:
    bench["状态"] = "占用"
    bench["占用检查号"] = inspection_no
    bench["占用组单号"] = group_no


def release_benches_for(inspection_no: str) -> list[str]:
    """释放该检查占用的全部台位，返回释放的台位编号。"""
    freed = []
    for bench in store.rows(BENCH_MODULE):
        if bench.get("占用检查号") == inspection_no:
            bench["状态"] = "空闲"
            bench["占用检查号"] = ""
            bench["占用组单号"] = ""
            freed.append(str(bench.get("台位编号", "")))
    return freed


def wait_reason(preferred: str | None = None) -> str:
    if preferred:
        return f"检测台{preferred}被占用，等待空出台位"
    return "检测台全部被占用，等待空出台位"


def next_group_no() -> str:
    highest = 0
    for row in store.rows(GROUP_MODULE):
        group_no = str(row.get("组单号") or "")
        if group_no.startswith("SG-") and group_no[3:].isdigit():
            highest = max(highest, int(group_no[3:]))
    return f"SG-{highest + 1:04d}"


def create_item(
    group_no: str,
    commcheck: dict[str, Any],
    operator: str,
    preferred_bench: str | None = None,
    device: str = "",
) -> dict[str, Any]:
    """生成一条组单条目并尽量预约检测台；约不到就带等待原因。

    条目生成后原检查挂上复测待办，等信号测试结论回写时才结清。
    """
    rows = store.rows(GROUP_MODULE)
    inspection_no = str(commcheck.get("登记编号") or "")
    commcheck["pending"] = True
    item = {
        "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
        "组单号": group_no,
        "原检查号": inspection_no,
        "通信设备": device or str(commcheck.get("通信设备") or ""),
        "检测台": "",
        "台位占用": "",
        "送测人": operator or str(commcheck.get("负责人") or ""),
        "等待原因": "",
        "附注": "",
        "status": "待受理",
        "pending": True,
        "abnormal": False,
    }
    bench = free_bench(preferred_bench)
    if bench is not None:
        occupy_bench(bench, inspection_no, group_no)
        item["检测台"] = str(bench.get("台位编号") or "")
        item["台位占用"] = "占用中"
    else:
        item["等待原因"] = wait_reason(preferred_bench)
    rows.append(item)
    return item


def accept_item(item: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
    """受理组单条目：凭组单把信号测试加进待测清单。

    来源已撤回的条目不生成新测试，直接标明撤销；已有办理中复测的
    检查只关联既有测试，保持同一检查只有一张在办理。
    """
    inspection_no = str(item.get("原检查号") or "")
    status = item.get("status")
    if status == "已受理":
        return item, f"检查{inspection_no}的复测已受理，不重复生成"
    if status in ("已办结", "已撤销"):
        return None, f"检查{inspection_no}的复测条目已{status}，不能受理"
    source = find_commcheck(inspection_no)
    if source is None or source.get("status") == "已撤回":
        item["status"] = "已撤销"
        item["pending"] = False
        item["abnormal"] = True
        item["等待原因"] = ""
        item["附注"] = f"{item.get('附注') or ''} 原检查{inspection_no}已撤回".strip()
        if item.get("检测台"):
            item["台位占用"] = "已释放"
        release_benches_for(inspection_no)
        return item, f"原检查{inspection_no}已撤回，不得生成新测试"
    if source.get("status") != "已确认":
        return None, f"原检查{inspection_no}未确认，暂无送测资格"
    test = active_test(inspection_no)
    created = False
    if test is None:
        if not item.get("检测台"):
            bench = free_bench(None)
            if bench is None:
                item["等待原因"] = wait_reason(None)
                return item, f"检查{inspection_no}暂不受理：{item['等待原因']}"
            occupy_bench(bench, inspection_no, str(item.get("组单号") or ""))
            item["检测台"] = str(bench.get("台位编号") or "")
            item["台位占用"] = "占用中"
            item["等待原因"] = ""
        tests = store.rows(TEST_MODULE)
        test = {
            "id": max((int(row.get("id", 0)) for row in tests), default=0) + 1,
            "测试时间": "",
            "信号频率": "",
            "信号强度": "",
            "通信协议": "",
            "通信设备": item.get("通信设备", ""),
            "原检查号": inspection_no,
            "检测台": item.get("检测台", ""),
            "登记编号": "",
            "负责人": item.get("送测人", ""),
            "附注": f"组单{item.get('组单号', '')}",
            "status": "待确认",
            "pending": True,
            "abnormal": False,
        }
        test["登记编号"] = f"SIGN-{test['id']:04d}"
        tests.append(test)
        created = True
    item["status"] = "已受理"
    item["pending"] = True
    item["等待原因"] = ""
    item["附注"] = f"信号测试#{test['id']}"
    if created:
        return item, f"检查{inspection_no}已受理，生成信号测试#{test['id']}"
    return item, f"检查{inspection_no}已有办理中的复测，关联信号测试#{test['id']}"


def revoke_pending_items(inspection_no: str) -> int:
    """来源检查撤回：未受理的预约条目标撤销并释放台位，返回处理条数。"""
    count = 0
    for item in store.rows(GROUP_MODULE):
        if item.get("原检查号") != inspection_no or item.get("status") != "待受理":
            continue
        item["status"] = "已撤销"
        item["pending"] = False
        item["abnormal"] = True
        item["等待原因"] = ""
        item["附注"] = f"{item.get('附注') or ''} 原检查{inspection_no}已撤回".strip()
        if item.get("检测台"):
            item["台位占用"] = "已释放"
        count += 1
    release_benches_for(inspection_no)
    return count


def settle_inspection(inspection_no: str, conclusion: str) -> None:
    """信号测试出结论：只结清它所测的那次通信检查，并办结对应组单条目。"""
    for row in store.rows(CHECK_MODULE):
        if row.get("登记编号") == inspection_no:
            row["pending"] = False
            row["复测结论"] = conclusion
    for item in store.rows(GROUP_MODULE):
        if item.get("原检查号") == inspection_no and item.get("status") == "已受理":
            item["status"] = "已办结"
            item["pending"] = False
            if item.get("检测台"):
                item["台位占用"] = "已释放"
    release_benches_for(inspection_no)


def resend_group(group_no: str) -> tuple[dict[str, Any] | None, str]:
    """重发组单：待受理的补受理，已受理/已办结/已撤销的保持原样不重复。"""
    items = [row for row in store.rows(GROUP_MODULE) if row.get("组单号") == group_no]
    if not items:
        return None, f"组单{group_no}不存在"
    details = []
    for item in items:
        inspection_no = str(item.get("原检查号") or "")
        status = item.get("status")
        if status == "待受理":
            _, message = accept_item(item)
            details.append(f"{inspection_no}：{message}")
        elif status == "已受理":
            test = active_test(inspection_no)
            label = f"信号测试#{test['id']}" if test else "待测清单"
            details.append(f"{inspection_no}：复测仍在办理（{label}），不重复生成")
        else:
            details.append(f"{inspection_no}：条目已{status}，不重发")
    summary = {"组单号": group_no, "条目": len(items)}
    return summary, f"组单{group_no}重发完成；" + "；".join(details)
