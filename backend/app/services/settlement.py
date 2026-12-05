"""分段结算审核领域服务。

灾后恢复方案按阶段提交实际工程额，生成可签收的财务凭条。财务先出「受理凭条」
供核对，只有「准付确认」才代表可付款资格；同一资金来源的可付余额在准付确认时
原子占用，任何凭条重复签收都只占用一次额度。
"""
from __future__ import annotations

from datetime import datetime
import re
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

SETTLEMENT_MODULE = "settlement_review"
VOUCHER_MODULE = "finance_voucher"
RECEIPT_MODULE = "finance_receipt"
REHAB_MODULE = "rehab_plan"
FUND_MODULE = "fund_expend"

SETTLEMENT_STATUS_ORDER = ["待受理", "已受理", "待调整", "准付确认", "已付款", "已作废"]
VOUCHER_STATUS_ORDER = ["待受理", "已受理", "待调整", "准付确认", "已付款", "已作废"]

APPROVED_PLAN_STATUSES = {"已制定", "实施中", "已完成", "已评估"}

RECEIPT_ACCEPT = "受理凭条"
RECEIPT_AUTH = "准付确认"
RECEIPT_PAY = "付款回执"
RECEIPT_ADJUST = "待调整通知"
RECEIPT_CONTINUE = "继续回签"
RECEIPT_VOID = "作废通知"

# 只有完成准付确认的凭条才具备付款资格。
PAYABLE_STATUSES = {"准付确认"}


def _money(value: Any) -> float:
    """把「3万」「50000元（前期勘察）」这类台账文本解析成金额（元）。"""
    if isinstance(value, bool):
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "").replace(",", "").replace("，", "").strip()
    total = 0.0
    matched = False
    pattern = re.compile(r"(-?\d+(?:\.\d+)?)\s*(亿|万|元)?")
    for number, unit in pattern.findall(text):
        matched = True
        amount = float(number)
        total += amount * {"亿": 1e8, "万": 1e4}.get(unit or "", 1)
    return total if matched else 0.0


def _format_money(value: float) -> str:
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value))}元"
    return f"{value:.2f}元"


def _as_float(value: Any, field: str) -> float:
    try:
        amount = _money(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field}必须是数字") from None
    if amount <= 0:
        raise ValueError(f"{field}必须大于 0")
    return round(amount, 2)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _year() -> str:
    return datetime.now().strftime("%Y")


def _next_id(module: str) -> int:
    return max((int(row.get("id", 0)) for row in store.rows(module)), default=0) + 1


def _find(module: str, entry_id: int) -> dict[str, Any] | None:
    return store.find(module, entry_id)


def _history(row: dict[str, Any], event: str, actor: str, note: str = "") -> None:
    row.setdefault("history", []).append({
        "event": event,
        "actor": actor,
        "at": _now(),
        "note": note,
    })


def _fund_rows(source: str) -> list[dict[str, Any]]:
    return [row for row in store.rows(FUND_MODULE) if row.get("资金来源") == source]


def _spent_of(row: dict[str, Any]) -> float:
    return _money(row.get("已支出金额", row.get("已支出", 0)))


def fund_summary(source: str) -> dict[str, Any]:
    """按资金来源汇总预算、实付与已占额度，得到真实可付余额。"""
    ledgers = _fund_rows(source)
    budget = sum(_money(row.get("预算金额")) for row in ledgers)
    spent = sum(_spent_of(row) for row in ledgers)
    committed = sum(
        _money(settlement.get("已占额度"))
        for settlement in store.rows(SETTLEMENT_MODULE)
        if settlement.get("资金来源") == source
        and settlement.get("status") in PAYABLE_STATUSES
    )
    available = round(budget - spent - committed, 2)
    return {
        "资金来源": source,
        "预算金额": round(budget, 2),
        "已支出金额": round(spent, 2),
        "已占额度": round(committed, 2),
        "可付余额": available,
        "经费台账": [
            {"id": row.get("id"), "支出项目": row.get("支出项目"), "预算金额": _money(row.get("预算金额"))}
            for row in ledgers
        ],
    }


def _fund_ledger_id(settlement: dict[str, Any]) -> int | None:
    explicit = settlement.get("经费台账")
    if explicit not in (None, ""):
        try:
            ledger_id = int(explicit)
        except (TypeError, ValueError):
            ledger_id = None
        if ledger_id is not None and _find(FUND_MODULE, ledger_id) is not None:
            return ledger_id
    rows = _fund_rows(str(settlement.get("资金来源") or ""))
    return int(rows[0]["id"]) if rows else None


def _linked_fund(plan: dict[str, Any]) -> dict[str, Any] | None:
    for module, ids in (plan.get("_cross_refs") or {}).items():
        if module != FUND_MODULE:
            continue
        for raw_id in ids:
            row = _find(FUND_MODULE, int(raw_id))
            if row is not None:
                return row
    return None


def _receipt_number(receipt_id: int) -> str:
    return f"HK-{_year()}-{receipt_id:04d}"


def _create_receipt(
    kind: str,
    settlement: dict[str, Any],
    voucher: dict[str, Any],
    actor: str,
    note: str = "",
    *,
    status: str = "有效",
) -> dict[str, Any]:
    """写一张不可覆盖的财务回执，作为已办历史与核销依据。"""
    rows = store.rows(RECEIPT_MODULE)
    receipt_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
    receipt = {
        "id": receipt_id,
        "回执号": _receipt_number(receipt_id),
        "回执类型": kind,
        "关联结算申请": settlement.get("id"),
        "原申请编号": settlement.get("申请编号"),
        "关联恢复方案": settlement.get("关联恢复方案"),
        "恢复阶段": settlement.get("恢复阶段"),
        "实际工程额": settlement.get("实际工程额"),
        "核准可付金额": settlement.get("核准可付金额"),
        "资金来源": settlement.get("资金来源"),
        "财务凭条号": voucher.get("凭条号"),
        "经办人": settlement.get("经办人"),
        "签收人": actor,
        "状态": status,
        "时间": _now(),
        "备注说明": note,
        "pending": status != "已完成",
        "abnormal": False,
    }
    rows.append(receipt)
    return receipt


def _receipt_for(settlement_id: int) -> list[dict[str, Any]]:
    return [
        row for row in store.rows(RECEIPT_MODULE)
        if row.get("关联结算申请") == settlement_id
    ]


def _existing_receipt(settlement_id: int, kind: str) -> dict[str, Any] | None:
    return next(
        (row for row in _receipt_for(settlement_id) if row.get("回执类型") == kind),
        None,
    )


def _voucher_for(settlement_id: int) -> dict[str, Any] | None:
    return next(
        (row for row in store.rows(VOUCHER_MODULE) if row.get("关联结算申请") == settlement_id),
        None,
    )


def _plan_approved(plan: dict[str, Any]) -> bool:
    return str(plan.get("status")) in APPROVED_PLAN_STATUSES


def _settlement_view(settlement: dict[str, Any]) -> dict[str, Any]:
    voucher = _voucher_for(int(settlement["id"]))
    receipts = sorted(_receipt_for(int(settlement["id"])), key=lambda row: int(row["id"]))
    plan = _find(REHAB_MODULE, int(settlement.get("关联恢复方案") or 0))
    fund = fund_summary(str(settlement.get("资金来源") or ""))
    return {
        "settlement": settlement,
        "voucher": voucher,
        "receipts": receipts,
        "rehab_plan": plan,
        "plan_approved": bool(plan and _plan_approved(plan)),
        "fund": fund,
        "trace": {
            "恢复阶段": settlement.get("恢复阶段"),
            "实际工程额": settlement.get("实际工程额"),
            "核准可付金额": settlement.get("核准可付金额"),
            "已占额度": settlement.get("已占额度"),
            "已付款额": settlement.get("已付款额"),
            "原申请编号": settlement.get("申请编号"),
            "财务凭条号": voucher.get("凭条号") if voucher else None,
            "承办去向": settlement.get("承办去向"),
        },
    }


# ---------------------------------------------------------------------------
# 写操作
# ---------------------------------------------------------------------------


def _new_settlement_values(plan: dict[str, Any], values: dict[str, Any]) -> tuple[dict[str, Any], str]:
    stage = str(values.get("恢复阶段") or values.get("阶段") or "").strip()
    if not stage:
        raise ValueError("缺少恢复阶段")
    amount = _as_float(
        values.get("实际工程额", values.get("工程额", values.get("金额"))), "实际工程额"
    )
    linked = _linked_fund(plan)
    source = str(
        values.get("资金来源")
        or (linked or {}).get("资金来源")
        or ""
    ).strip()
    if not source:
        raise ValueError("缺少资金来源，无法核定可付金额")
    ledger_raw = values.get("经费台账")
    ledger_id = None
    if ledger_raw not in (None, ""):
        try:
            ledger_id = int(ledger_raw)
        except (TypeError, ValueError):
            raise ValueError("经费台账必须是有效台账编号") from None
    elif linked is not None:
        ledger_id = int(linked["id"])
    result: dict[str, Any] = {}
    result["关联恢复方案"] = str(plan.get("id"))
    result["恢复阶段"] = stage
    result["实际工程额"] = amount
    allowed = values.get("核准可付金额", values.get("可付金额"))
    result["核准可付金额"] = _as_float(allowed, "核准可付金额") if allowed not in (None, "") else amount
    result["资金来源"] = source
    if ledger_id is not None:
        result["经费台账"] = ledger_id
    result["经办人"] = str(values.get("经办人") or plan.get("负责人") or "经办人")
    result["申请编号"] = str(values.get("申请编号") or "")
    result["请求号"] = str(values.get("请求号") or values.get("idempotency_key") or "")
    result["备注说明"] = str(values.get("备注说明") or f"灾后恢复分段结算：{stage}")
    return result, source


def submit_settlement(
    plan_id: int,
    values: dict[str, Any] | None = None,
    *,
    actor: str | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """从已获准的灾后恢复方案提交一个阶段的实际工程额并生成财务凭条。"""
    values = dict(values or {})
    request_id = str(values.get("请求号") or values.get("idempotency_key") or "")
    with store.edit_set([SETTLEMENT_MODULE, VOUCHER_MODULE, RECEIPT_MODULE, FUND_MODULE]):
        if request_id:
            existing = next(
                (row for row in store.rows(SETTLEMENT_MODULE)
                 if row.get("请求号") == request_id),
                None,
            )
            if existing is not None:
                return existing, "同一请求已提交，返回原分段结算申请，未重复生成凭条"
        plan = _find(REHAB_MODULE, plan_id)
        if plan is None:
            return None, f"恢复方案 {plan_id} 不存在或已归档"
        if not _plan_approved(plan):
            return None, f"恢复方案尚未获准（当前状态：{plan.get('status')}），不能提交分段结算"
        try:
            prepared, source = _new_settlement_values(plan, values)
        except ValueError as error:
            return None, str(error)
        rows = store.rows(SETTLEMENT_MODULE)
        settlement_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        apply_number = prepared.get("申请编号") or f"JS-{_year()}-{settlement_id:04d}"
        settlement = {
            "id": settlement_id,
            "申请编号": apply_number,
            "关联恢复方案": prepared["关联恢复方案"],
            "恢复阶段": prepared["恢复阶段"],
            "实际工程额": prepared["实际工程额"],
            "核准可付金额": prepared["核准可付金额"],
            "已占额度": 0.0,
            "已付款额": 0.0,
            "资金来源": prepared["资金来源"],
            "经费台账": prepared.get("经费台账"),
            "经办人": prepared["经办人"],
            "财务凭条号": "",
            "受理回执号": "",
            "准付回执号": "",
            "付款回执号": "",
            "承办去向": "已提交，待财务核对",
            "最近阻断": "",
            "请求号": prepared["请求号"],
            "备注说明": prepared["备注说明"],
            "status": "待受理",
            "pending": True,
            "abnormal": False,
            "提交时间": _now(),
            "history": [],
        }
        voucher_rows = store.rows(VOUCHER_MODULE)
        voucher_id = max((int(row.get("id", 0)) for row in voucher_rows), default=0) + 1
        voucher_number = f"PZ-{_year()}-{voucher_id:04d}"
        voucher = {
            "id": voucher_id,
            "凭条号": voucher_number,
            "关联结算申请": settlement_id,
            "原申请编号": apply_number,
            "关联恢复方案": prepared["关联恢复方案"],
            "恢复阶段": prepared["恢复阶段"],
            "实际工程额": prepared["实际工程额"],
            "核准可付金额": prepared["核准可付金额"],
            "已占额度": 0.0,
            "资金来源": prepared["资金来源"],
            "经办人": prepared["经办人"],
            "签收人": "",
            "受理回执号": "",
            "准付回执号": "",
            "付款回执号": "",
            "重复签收": 0,
            "status": "待受理",
            "pending": True,
            "abnormal": False,
            "签发时间": _now(),
            "history": [],
        }
        settlement["财务凭条号"] = voucher_number
        _history(settlement, "提交分段结算", actor or prepared["经办人"], f"{prepared['恢复阶段']}，实际工程额{_format_money(prepared['实际工程额'])}")
        _history(voucher, "生成财务凭条", actor or prepared["经办人"], f"待财务受理，资金来源{source}")
        rows.append(settlement)
        voucher_rows.append(voucher)
        return settlement, f"已生成财务凭条 {voucher_number}，当前待财务受理（受理凭条仅供核对，尚不可付款）"


def _get_pair(settlement_id: int) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    settlement = _find(SETTLEMENT_MODULE, settlement_id)
    voucher = _voucher_for(settlement_id) if settlement else None
    return settlement, voucher


def _set_status(settlement: dict[str, Any], voucher: dict[str, Any] | None, status: str) -> None:
    settlement["status"] = status
    settlement["pending"] = status not in ("已付款", "已作废")
    settlement["abnormal"] = False
    if voucher is not None:
        voucher["status"] = status
        voucher["pending"] = status not in ("已付款", "已作废")
        voucher["abnormal"] = False


def accept(settlement_id: int, actor: str = "财务", note: str = "") -> tuple[dict[str, Any] | None, str]:
    """财务受理并出具受理凭条；仅供核对，不产生付款资格。"""
    with store.edit_set([SETTLEMENT_MODULE, VOUCHER_MODULE, RECEIPT_MODULE]):
        settlement, voucher = _get_pair(settlement_id)
        if settlement is None:
            return None, f"分段结算申请 {settlement_id} 不存在或已归档"
        if voucher is None:
            return None, "财务凭条缺失，无法受理"
        existing = _existing_receipt(settlement_id, RECEIPT_ACCEPT)
        if settlement.get("status") in ("已受理", "准付确认", "已付款") and existing:
            return settlement, f"该凭条已受理，受理凭条 {existing['回执号']} 可继续核对，未重复签收"
        if settlement.get("status") == "待调整":
            return None, "该凭条当前为待调整，请先继续回签再重新受理核对"
        if settlement.get("status") in ("已作废",):
            return None, "凭条已作废，不能受理"
        settlement["受理时间"] = _now()
        settlement["受理回执号"] = ""
        settlement["承办去向"] = "已受理，交财务核对"
        _set_status(settlement, voucher, "已受理")
        receipt = _create_receipt(RECEIPT_ACCEPT, settlement, voucher, actor, note or "审批受理凭条，仅供财务核对，付款人不得据此付款")
        settlement["受理回执号"] = receipt["回执号"]
        voucher["受理回执号"] = receipt["回执号"]
        voucher["签收人"] = actor
        _history(settlement, "财务受理", actor, f"受理凭条 {receipt['回执号']}，未发准付确认")
        _history(voucher, "签收受理凭条", actor, receipt["回执号"])
        return settlement, f"已受理，受理凭条 {receipt['回执号']} 仅供财务核对；未发准付确认，暂不可付款"


def mark_adjust(settlement_id: int, actor: str = "财务", note: str = "") -> tuple[dict[str, Any] | None, str]:
    """财务说明该阶段需调整，保留原申请与凭条，不释放任何额度。"""
    with store.edit_set([SETTLEMENT_MODULE, VOUCHER_MODULE, RECEIPT_MODULE]):
        settlement, voucher = _get_pair(settlement_id)
        if settlement is None:
            return None, f"分段结算申请 {settlement_id} 不存在或已归档"
        if settlement.get("status") == "待调整":
            return settlement, "已处于待调整，经办人补充后可直接继续回签"
        if settlement.get("status") in ("准付确认", "已付款"):
            return None, "已准付确认/已付款的凭条不能直接标记待调整，请先走冲销流程"
        if settlement.get("status") == "已作废":
            return None, "凭条已作废，不能标记待调整"
        _set_status(settlement, voucher, "待调整")
        settlement["待调整时间"] = _now()
        settlement["承办去向"] = "待调整，待经办人补充后继续回签"
        receipt = _create_receipt(RECEIPT_ADJUST, settlement, voucher, actor, note or "财务要求调整，原申请保留可追")
        _history(settlement, "标记待调整", actor, receipt["回执号"])
        _history(voucher, "标记待调整", actor, receipt["回执号"])
        return settlement, f"已标记待调整，回执 {receipt['回执号']}；原申请与财务凭条保留可追"


def continue_countersign(
    settlement_id: int,
    actor: str = "财务",
    note: str = "",
    *,
    amount: float | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """待调整的凭条继续回签，可同时调整核准可付金额，不前清历史。"""
    with store.edit_set([SETTLEMENT_MODULE, VOUCHER_MODULE, RECEIPT_MODULE]):
        settlement, voucher = _get_pair(settlement_id)
        if settlement is None:
            return None, f"分段结算申请 {settlement_id} 不存在或已归档"
        if settlement.get("status") == "已受理":
            existing = _existing_receipt(settlement_id, RECEIPT_CONTINUE)
            return settlement, f"已继续回签（{existing['回执号'] if existing else '已受理'}），可重新核对"
        if settlement.get("status") != "待调整":
            return None, f"当前状态为{settlement.get('status')}，只有待调整的凭条需要继续回签"
        if amount is not None and voucher is not None:
            voucher["核准可付金额"] = amount
            settlement["核准可付金额"] = amount
        _set_status(settlement, voucher, "已受理")
        settlement["承办去向"] = "继续回签，重新交财务核对"
        receipt = _create_receipt(RECEIPT_CONTINUE, settlement, voucher, actor, note or "继续回签，重新受理核对；历史处理记录全部保留")
        _history(settlement, "继续回签", actor, receipt["回执号"])
        _history(voucher, "继续回签", actor, receipt["回执号"])
        return settlement, f"已继续回签，回执 {receipt['回执号']}；此前受理、待调整与准付阻断记录均保留"


def authorize(settlement_id: int, actor: str = "财务", note: str = "") -> tuple[dict[str, Any] | None, str]:
    """出具准付确认；按资金来源可付余额原子占用，不自动拆分金额。"""
    with store.edit_set([SETTLEMENT_MODULE, VOUCHER_MODULE, RECEIPT_MODULE, FUND_MODULE]):
        settlement, voucher = _get_pair(settlement_id)
        if settlement is None:
            return None, f"分段结算申请 {settlement_id} 不存在或已归档"
        if voucher is None:
            return None, "财务凭条缺失，无法准付确认"
        if settlement.get("status") == "已付款":
            existing = _existing_receipt(settlement_id, RECEIPT_AUTH)
            return settlement, f"该凭条已完成付款（准付回执 {existing['回执号'] if existing else '已存在'}），不再重复占用额度"
        if settlement.get("status") == "准付确认":
            existing = _existing_receipt(settlement_id, RECEIPT_AUTH)
            if existing:
                voucher["重复签收"] = int(voucher.get("重复签收") or 0) + 1
            return settlement, f"该凭条已准付确认（{existing['回执号'] if existing else '已确认'}），重复签收不重复占用经费"
        if settlement.get("status") not in ("已受理", "待调整"):
            return None, f"当前状态为{settlement.get('status')}，须先由财务受理并出具受理凭条，才能准付确认"
        amount = _money(settlement.get("核准可付金额"))
        source = str(settlement.get("资金来源") or "")
        fund = fund_summary(source)
        available = fund["可付余额"]
        if amount > available + 1e-9:
            settlement["最近阻断"] = (
                f"可付余额不足：本段核准可付{_format_money(amount)}，"
                f"资金来源可付余额{_format_money(max(available, 0))}，不自动拆分"
            )
            settlement["承办去向"] = "余额不足，可调整金额后继续回签"
            _history(settlement, "准付确认受阻", actor, settlement["最近阻断"])
            _history(voucher, "准付确认受阻", actor, settlement["最近阻断"])
            return None, (
                f"不能准付确认：本段需{_format_money(amount)}，{source}可付余额仅"
                f"{_format_money(max(available, 0))}；不自动拆分为{_format_money(max(available, 0))}，"
                "请标记待调整或继续回签后重新核定"
            )
        settlement["已占额度"] = round(amount, 2)
        settlement["最近阻断"] = ""
        settlement["准付时间"] = _now()
        settlement["承办去向"] = "已准付确认，可交付款人执行"
        _set_status(settlement, voucher, "准付确认")
        receipt = _create_receipt(RECEIPT_AUTH, settlement, voucher, actor, note or "准付确认，仅此凭条可消费付款")
        settlement["准付回执号"] = receipt["回执号"]
        voucher["准付回执号"] = receipt["回执号"]
        voucher["已占额度"] = round(amount, 2)
        voucher["签收人"] = actor
        _history(settlement, "准付确认", actor, f"{receipt['回执号']}，占额度{_format_money(amount)}")
        _history(voucher, "准付确认", actor, receipt["回执号"])
        return settlement, (
            f"已发准付确认 {receipt['回执号']}，占用{_format_money(amount)}；"
            f"{source}剩余可付余额{_format_money(available - amount)}"
        )


def _debit_ledger(ledger: dict[str, Any], amount: float) -> None:
    current = _spent_of(ledger)
    total = round(current + amount, 2)
    ledger["已支出金额"] = total
    ledger["已支出"] = _format_money(total)
    budget = _money(ledger.get("预算金额"))
    ledger["余额"] = _format_money(max(budget - total, 0))
    ledger.setdefault("付款流水", []).append({
        "金额": amount,
        "时间": _now(),
        "说明": "分段结算付款",
    })


def _debit_source(source: str, amount: float, preferred_id: int | None) -> tuple[list[dict[str, Any]], str]:
    """按资金来源扣款：先扣关联台账，不足部分在来源内其他台账续扣。

    可付资格是「资金来源」级别的，台账只是同一来源下的分项，因此付款必须
    落在来源池里，避免某一张台账预算较小而误判整笔不可付。
    """
    remaining = round(amount, 2)
    touched: list[dict[str, Any]] = []
    ledgers = sorted(
        _fund_rows(source),
        key=lambda row: 0 if row.get("id") == preferred_id else 1,
    )
    for ledger in ledgers:
        room = round(_money(ledger.get("预算金额")) - _spent_of(ledger), 2)
        if room <= 0:
            continue
        take = min(room, remaining)
        _debit_ledger(ledger, take)
        touched.append(ledger)
        remaining = round(remaining - take, 2)
        if remaining <= 0:
            break
    if remaining > 1e-9:
        return touched, f"经费台账余额不足{_format_money(remaining)}，付款中止，准付确认仍保留"
    return touched, ""


def pay(settlement_id: int, actor: str = "付款人", note: str = "") -> tuple[dict[str, Any] | None, str]:
    """付款人消费准付确认；重复付款回包只回读原回执，不重复扣款。"""
    with store.edit_set([SETTLEMENT_MODULE, VOUCHER_MODULE, RECEIPT_MODULE, FUND_MODULE]):
        settlement, voucher = _get_pair(settlement_id)
        if settlement is None:
            return None, f"分段结算申请 {settlement_id} 不存在或已归档"
        if voucher is None:
            return None, "财务凭条缺失，无法付款"
        if settlement.get("status") == "已付款":
            existing = _existing_receipt(settlement_id, RECEIPT_PAY)
            return settlement, (
                f"付款已完成，付款回执 {existing['回执号'] if existing else '已存在'} 可再次取回，未重复扣款"
            )
        if settlement.get("status") != "准付确认" or not _existing_receipt(settlement_id, RECEIPT_AUTH):
            return None, (
                f"当前状态为{settlement.get('status')}：只有准付确认可付款；"
                "受理凭条仅供财务核对，付款人不能消费"
            )
        amount = _money(settlement.get("已占额度")) or _money(settlement.get("核准可付金额"))
        source = str(settlement.get("资金来源") or "")
        ledgers, error = _debit_source(source, amount, _fund_ledger_id(settlement))
        if error:
            return None, error
        settlement["已付款额"] = round(_money(settlement.get("已付款额")) + amount, 2)
        settlement["已占额度"] = 0.0
        settlement["付款时间"] = _now()
        settlement["付款人"] = actor
        settlement["承办去向"] = "已付款，阶段核销完成"
        _set_status(settlement, voucher, "已付款")
        voucher["已占额度"] = 0.0
        receipt = _create_receipt(
            RECEIPT_PAY, settlement, voucher, actor,
            note or f"实际扣款{_format_money(amount)}，可按回执号重复取回",
            status="已完成",
        )
        settlement["付款回执号"] = receipt["回执号"]
        voucher["付款回执号"] = receipt["回执号"]
        _history(settlement, "确认付款", actor, f"{receipt['回执号']}，实际扣款{_format_money(amount)}")
        _history(voucher, "确认付款", actor, receipt["回执号"])
        balance = _format_money(fund_summary(source)["可付余额"])
        return settlement, (
            f"付款完成，付款回执 {receipt['回执号']}；实际扣款{_format_money(amount)}，"
            f"{source}剩余可付余额{balance}"
        )


def void(settlement_id: int, actor: str = "财务", note: str = "") -> tuple[dict[str, Any] | None, str]:
    with store.edit_set([SETTLEMENT_MODULE, VOUCHER_MODULE, RECEIPT_MODULE]):
        settlement, voucher = _get_pair(settlement_id)
        if settlement is None:
            return None, f"分段结算申请 {settlement_id} 不存在或已归档"
        if settlement.get("status") == "已作废":
            return settlement, "该凭条已作废，历史记录保留"
        if settlement.get("status") in ("准付确认", "已付款"):
            return None, "已准付确认或已付款的凭条不能直接作废"
        _set_status(settlement, voucher, "已作废")
        settlement["已占额度"] = 0.0
        settlement["承办去向"] = "已作废，原申请仅作历史留档"
        receipt = _create_receipt(RECEIPT_VOID, settlement, voucher, actor, note or "作废留档，不删除原申请")
        _history(settlement, "作废申请", actor, receipt["回执号"])
        if voucher is not None:
            _history(voucher, "作废凭条", actor, receipt["回执号"])
        return settlement, f"已作废，回执 {receipt['回执号']}；已办历史仍可追"


def run_action(
    settlement_id: int,
    action: str,
    values: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, str]:
    values = dict(values or {})
    actor = str(values.get("签收人") or values.get("经办人") or values.get("actor") or "财务")
    note = str(values.get("备注说明") or values.get("note") or values.get("remark") or "")
    amount = None
    raw_amount = values.get("核准可付金额", values.get("调整金额", values.get("可付金额")))
    if raw_amount not in (None, ""):
        amount = _as_float(raw_amount, "核准可付金额")
    handlers = {
        "受理核验": accept,
        "准付确认": authorize,
        "确认付款": pay,
        "标记待调整": mark_adjust,
        "继续回签": lambda sid, who, why: continue_countersign(sid, who, why, amount=amount),
        "作废申请": void,
        "作废凭条": void,
    }
    handler = handlers.get(action)
    if handler is None:
        return None, f"动作「{action}」不属于分段结算可执行范围"
    return handler(settlement_id, actor, note)


def list_plan_settlements(plan_id: int) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str]:
    plan = _find(REHAB_MODULE, plan_id)
    if plan is None:
        return None, [], f"恢复方案 {plan_id} 不存在或已归档"
    settlements = [
        row for row in store.rows(SETTLEMENT_MODULE)
        if str(row.get("关联恢复方案")) == str(plan_id)
    ]
    return plan, [_settlement_view(row) for row in settlements], ""


def settlement_detail(settlement_id: int) -> dict[str, Any] | None:
    settlement = _find(SETTLEMENT_MODULE, settlement_id)
    if settlement is None:
        return None
    view = _settlement_view(settlement)
    view["pending_receipts"] = [row for row in view["receipts"] if row.get("状态") != "已完成"]
    view["payment_ready"] = settlement.get("status") in PAYABLE_STATUSES
    return view


def all_settlements() -> list[dict[str, Any]]:
    return [_settlement_view(row) for row in store.rows(SETTLEMENT_MODULE)]


# ---------------------------------------------------------------------------
# 通用路由的服务适配层
# ---------------------------------------------------------------------------


class SettlementReviewService(BaseModuleService):
    MODULE = SETTLEMENT_MODULE
    ENTITY = "分段结算申请"
    LIST_FIELDS = [
        "申请编号", "关联恢复方案", "恢复阶段", "实际工程额", "核准可付金额",
        "资金来源", "经办人", "财务凭条号", "承办去向", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联恢复方案", "恢复阶段", "实际工程额", "资金来源"]
    STATUS_ORDER = SETTLEMENT_STATUS_ORDER
    ACTION_RULES = {
        "提交审核": "待受理",
        "受理核验": "已受理",
        "准付确认": "准付确认",
        "确认付款": "已付款",
        "标记待调整": "待调整",
        "继续回签": "已受理",
        "作废申请": "已作废",
    }
    NEGATIVE_ACTIONS = ["作废申请"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        raw_plan = values.get("关联恢复方案")
        try:
            plan_id = int(str(raw_plan).strip())
        except (TypeError, ValueError):
            return None, ["关联恢复方案"]
        entry, message = submit_settlement(plan_id, values)
        if entry is None:
            return None, [message]
        return entry, []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        return run_action(entry_id, action, values)


class FinanceVoucherService(BaseModuleService):
    MODULE = VOUCHER_MODULE
    ENTITY = "财务凭条"
    LIST_FIELDS = [
        "凭条号", "原申请编号", "关联恢复方案", "恢复阶段", "实际工程额",
        "核准可付金额", "已占额度", "资金来源", "经办人", "签收人", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联结算申请"]
    STATUS_ORDER = VOUCHER_STATUS_ORDER
    ACTION_RULES = {
        "受理核验": "已受理",
        "准付确认": "准付确认",
        "确认付款": "已付款",
        "标记待调整": "待调整",
        "继续回签": "已受理",
        "作废凭条": "已作废",
    }
    NEGATIVE_ACTIONS = ["作废凭条"]

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        voucher = _find(VOUCHER_MODULE, entry_id)
        if voucher is None:
            return None, f"财务凭条 {entry_id} 不存在或已归档"
        entry, message = run_action(int(voucher["关联结算申请"]), action, values)
        return entry, message


class FinanceReceiptService(BaseModuleService):
    MODULE = RECEIPT_MODULE
    ENTITY = "财务回执"
    LIST_FIELDS = [
        "回执号", "回执类型", "原申请编号", "关联恢复方案", "恢复阶段",
        "实际工程额", "核准可付金额", "资金来源", "财务凭条号", "签收人", "备注说明",
    ]
    REQUIRED_FIELDS = ["回执类型", "关联结算申请"]
    STATUS_ORDER = ["有效", "已完成", "已冲销"]
    ACTION_RULES = {}
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        return None, "财务回执为不可改写的已办记录，只能查询取回"
