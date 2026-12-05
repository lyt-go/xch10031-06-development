"""分段结算专用接口：从灾后恢复方案提交、按方案回查、以及资金来源余额。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.schemas import ActionResult, EntryPayload
from app.services.settlement import (
    all_settlements,
    fund_summary,
    list_plan_settlements,
    settlement_detail,
    submit_settlement,
)
from app.store import store

router = APIRouter(prefix="/api", tags=["分段结算"])


@router.get("/rehab_plan/{plan_id}/settlements")
def plan_settlements(plan_id: int) -> dict[str, Any]:
    """回查方案下的各阶段分段结算、财务凭条与核销回执。"""
    plan, settlements, message = list_plan_settlements(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail=message)
    return {
        "rehab_plan": {
            "id": plan.get("id"),
            "status": plan.get("status"),
            "label": plan.get("恢复区域") or plan.get("关联火情") or f"方案{plan.get('id')}",
            "关联火情": plan.get("关联火情"),
            "恢复区域": plan.get("恢复区域"),
            "恢复措施": plan.get("恢复措施"),
            "投入资金": plan.get("投入资金"),
            "负责人": plan.get("负责人"),
            "approved": plan.get("status") in {
                "已制定", "实施中", "已完成", "已评估",
            },
        },
        "settlements": settlements,
        "total": len(settlements),
        "trace_hint": "每张财务凭条均可回查获准的恢复阶段与实际工程额",
    }


@router.post("/rehab_plan/{plan_id}/settlements", response_model=ActionResult)
def submit_from_plan(plan_id: int, payload: EntryPayload) -> ActionResult:
    """灾后恢复提交分段结算，生成可签收的财务凭条。"""
    try:
        entry, message = submit_settlement(plan_id, payload.values)
    except ValueError as error:
        return ActionResult(ok=False, message=str(error))
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.get("/settlements")
def list_all_settlements() -> dict[str, Any]:
    items = all_settlements()
    return {"items": items, "total": len(items)}


@router.get("/settlements/{settlement_id}")
def get_settlement(settlement_id: int) -> dict[str, Any]:
    view = settlement_detail(settlement_id)
    if view is None:
        raise HTTPException(status_code=404, detail=f"分段结算申请 {settlement_id} 不存在或已归档")
    return view


@router.get("/fund_expend/sources/balance")
def source_balance(source: str = Query(min_length=1)) -> dict[str, Any]:
    return fund_summary(source)


@router.get("/finance_receipts/{receipt_id}")
def get_receipt(receipt_id: int) -> dict[str, Any]:
    """回执可重复取回；付款回执同样按编号再次读取，不触发扣款。"""
    row = store.find("finance_receipt", receipt_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"财务回执 {receipt_id} 不存在或已归档")
    return row
