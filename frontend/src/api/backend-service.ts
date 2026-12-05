import { fetchJson, request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters)
  query.set('size', '200')
  const items: EntryRow[] = []
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    const response = await request(`/api/${key}?${query}`)
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

export type SettlementTrace = {
  恢复阶段: string
  实际工程额: number
  核准可付金额: number
  已占额度: number
  已付款额: number
  原申请编号: string
  财务凭条号: string | null
  承办去向: string | null
}

export type Receipt = {
  id: number
  回执号: string
  回执类型: string
  关联结算申请: number
  签收人: string
  时间: string
  备注说明: string
  状态: string
  [key: string]: string | number
}

export type SettlementView = {
  settlement: {
    id: number
    申请编号: string
    关联恢复方案: string
    恢复阶段: string
    实际工程额: number
    核准可付金额: number
    已占额度: number
    资金来源: string
    经办人: string
    财务凭条号: string
    承办去向: string
    最近阻断: string
    status: string
    history: { event: string; actor: string; at: string; note: string }[]
    [key: string]: unknown
  }
  voucher: { id: number; 凭条号: string; status: string; 重复签收: number; history: unknown[] } | null
  receipts: Receipt[]
  rehab_plan: { id: number; status: string; 恢复区域?: string; 恢复措施?: string; 投入资金?: string } | null
  plan_approved: boolean
  fund: {
    资金来源: string
    预算金额: number
    已支出金额: number
    已占额度: number
    可付余额: number
    经费台账: { id: number; 支出项目: string; 预算金额: number }[]
  }
  trace: SettlementTrace
}

export async function listPlanSettlements(planId: number): Promise<{
  rehab_plan: SettlementView['rehab_plan']
  settlements: SettlementView[]
  total: number
}> {
  return fetchJson(`/api/rehab_plan/${planId}/settlements`)
}

export async function submitSettlement(
  planId: number,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/rehab_plan/${planId}/settlements`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runSettlementAction(
  id: number,
  action: string,
  values: Record<string, string> = {},
): Promise<ActionResult> {
  const response = await request(`/api/settlement_review/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, values }),
  })
  return await response.json()
}

export async function getSettlement(id: number): Promise<SettlementView> {
  return fetchJson(`/api/settlements/${id}`)
}

export async function getReceipt(id: number): Promise<Receipt> {
  return fetchJson(`/api/finance_receipts/${id}`)
}

export async function getSourceBalance(source: string): Promise<SettlementView['fund']> {
  return fetchJson(`/api/fund_expend/sources/balance?source=${encodeURIComponent(source)}`)
}
