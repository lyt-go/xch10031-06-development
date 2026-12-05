<template>
  <section class="page" data-testid="settlement-detail">
    <header class="page-head">
      <div>
        <h2>分段结算审核</h2>
        <p class="page-desc">
          从灾后恢复提交实际工程额生成财务凭条；财务受理只供核对，准付确认才可付款，重复签收只占用一次经费。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="refresh" type="button" @click="reload">重新读取</button>
        <RouterLink class="btn ghost" :to="`/rehab_plan/${planId}`">返回灾后恢复</RouterLink>
      </div>
    </header>

    <p v-if="state === 'error'" role="alert" class="error-text">{{ errorMessage }}</p>
    <p v-else-if="state === 'loading'" role="status">正在读取分段结算…</p>

    <template v-if="state === 'ready'">
      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">资金来源</span>
          <strong class="stat-value">{{ fundSource }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">可付余额</span>
          <strong class="stat-value">{{ money(fund?.可付余额) }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">已占额度（准付）</span>
          <strong class="stat-value">{{ money(fund?.已占额度) }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">已实际支出</span>
          <strong class="stat-value">{{ money(fund?.已支出金额) }}</strong>
        </article>
      </div>

      <p v-if="planHint" class="plan-hint">{{ planHint }}</p>

      <section v-for="view in settlements" :key="view.settlement.id" class="settlement-card">
        <header class="settlement-head">
          <div>
            <h3>{{ view.settlement.申请编号 }} · {{ view.settlement.恢复阶段 }}</h3>
            <span class="settlement-meta">
              原申请 {{ view.settlement.申请编号 }} ｜ 财务凭条 {{ view.settlement.财务凭条号 || '—' }} ｜
              经办人 {{ view.settlement.经办人 }}
            </span>
          </div>
          <span class="status-chip" :data-status="view.settlement.status">{{ view.settlement.status }}</span>
        </header>

        <dl class="trace-grid">
          <div><dt>恢复方案</dt><dd>#{{ view.settlement.关联恢复方案 }} {{ view.rehab_plan?.恢复区域 || '' }}</dd></div>
          <div><dt>实际工程额</dt><dd>{{ money(view.settlement.实际工程额) }}</dd></div>
          <div><dt>核准可付金额</dt><dd>{{ money(view.settlement.核准可付金额) }}</dd></div>
          <div><dt>已占额度</dt><dd>{{ money(view.settlement.已占额度) }}</dd></div>
          <div><dt>方案获准</dt><dd>{{ view.plan_approved ? '已获准' : '未获准' }}</dd></div>
          <div><dt>承办去向</dt><dd>{{ view.settlement.承办去向 || '—' }}</dd></div>
        </dl>

        <p v-if="view.settlement.最近阻断" class="block-note">
          {{ view.settlement.最近阻断 }}
        </p>

        <div class="receipt-block">
          <h4>财务回执（已办历史）</h4>
          <ul v-if="view.receipts.length" class="receipt-list">
            <li v-for="receipt in view.receipts" :key="receipt.id" :data-testid="`receipt-${receipt.id}`">
              <span class="receipt-type">{{ receipt.回执类型 }}</span>
              <span class="receipt-no">{{ receipt.回执号 }}</span>
              <span>{{ money(receipt.实际工程额) }}</span>
              <span>{{ receipt.签收人 }}</span>
              <span class="receipt-note">{{ receipt.备注说明 }}</span>
            </li>
          </ul>
          <p v-else class="empty-state">尚无财务回执</p>
        </div>

        <div class="row-actions">
          <input
            v-model="adjustAmounts[view.settlement.id]"
            class="adjust-input"
            type="number"
            min="1"
            placeholder="调整核准可付金额"
            :data-testid="`settlement-${view.settlement.id}-adjust`"
          />
          <button
            v-for="action in actionsFor(view)"
            :key="action"
            class="btn"
            type="button"
            :data-testid="`settlement-${view.settlement.id}-${action}`"
            :disabled="busyId === view.settlement.id"
            @click="perform(view, action)"
          >
            {{ action }}
          </button>
          <span class="hint">{{ hintFor(view) }}</span>
        </div>

        <div class="history-block">
          <h4>处理历史</h4>
          <ol class="history-list">
            <li v-for="(item, i) in view.settlement.history" :key="i">
              {{ item.at }} ｜ {{ item.actor }} ｜ {{ item.event }}
              <span v-if="item.note" class="receipt-note">{{ item.note }}</span>
            </li>
          </ol>
        </div>
      </section>
    </template>

    <p v-if="actionMessage" class="action-message" data-testid="action-message">{{ actionMessage }}</p>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import {
  listPlanSettlements,
  runSettlementAction,
  type SettlementView,
} from '@/api/backend-service'

const props = defineProps<{ planId: string }>()
const planId = computed(() => Number(props.planId))
const settlements = ref<SettlementView[]>([])
const state = ref<'loading' | 'ready' | 'error'>('loading')
const errorMessage = ref('')
const actionMessage = ref('')
const busyId = ref<number | null>(null)
const adjustAmounts = ref<Record<number, string>>({})

const fundSource = computed(() => settlements.value[0]?.fund.资金来源 ?? '—')
const fund = computed(() => settlements.value[0]?.fund)
const planHint = computed(() => {
  const plan = settlements.value[0]?.rehab_plan
  if (!plan) return ''
  return `恢复方案 #${plan.id} ｜ 当前状态 ${plan.status} ｜ 恢复措施 ${plan.恢复措施 || '—'}`
})

const ACTIONS = ['受理核验', '准付确认', '确认付款', '标记待调整', '继续回签', '作废申请']

function actionsFor(view: SettlementView): string[] {
  const status = view.settlement.status
  if (status === '已付款') return ['确认付款']
  if (status === '已作废') return []
  if (status === '待受理') return ['受理核验', '作废申请']
  if (status === '已受理') return ['准付确认', '标记待调整', '作废申请']
  if (status === '待调整') return ['继续回签', '准付确认', '作废申请']
  if (status === '准付确认') return ['确认付款', '准付确认']
  return ACTIONS
}

function hintFor(view: SettlementView): string {
  if (view.settlement.status === '待受理') return '待财务受理；受理凭条仅供核对，付款人不能付款'
  if (view.settlement.status === '已受理') return '已出受理凭条，尚未准付确认；付款人不能消费'
  if (view.settlement.status === '待调整') return '财务要求调整；原申请与回执保留，可继续回签'
  if (view.settlement.status === '准付确认') return '已准付确认；重复签收不重复占用经费'
  if (view.settlement.status === '已付款') return '已付款回执可按编号再次取回，不重复扣款'
  return ''
}

function money(value: number | string | null | undefined): string {
  const amount = Number(value ?? 0)
  return `${amount.toLocaleString('zh-CN')}元`
}

async function reload() {
  state.value = 'loading'
  errorMessage.value = ''
  try {
    const payload = await listPlanSettlements(planId.value)
    settlements.value = payload.settlements
    state.value = 'ready'
  } catch (error) {
    state.value = 'error'
    errorMessage.value = error instanceof Error ? error.message : '分段结算读取失败'
  }
}

async function perform(view: SettlementView, action: string) {
  busyId.value = view.settlement.id
  actionMessage.value = ''
  try {
    const values: Record<string, string> = {}
    const revised = adjustAmounts.value[view.settlement.id]
    if (revised && (action === '继续回签' || action === '准付确认')) {
      values['核准可付金额'] = revised
    }
    const result = await runSettlementAction(view.settlement.id, action, values)
    actionMessage.value = result.message
    if (result.ok) {
      adjustAmounts.value[view.settlement.id] = ''
      await reload()
    }
  } catch (error) {
    actionMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    busyId.value = null
  }
}

onMounted(reload)
</script>

<style scoped>
.plan-hint { font-size: 13px; color: var(--muted); margin: 0 0 12px; }
.settlement-card { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; margin-bottom: 14px; }
.settlement-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; }
.settlement-head h3 { margin: 0 0 4px; font-size: 15px; }
.settlement-meta { font-size: 12px; color: var(--muted); }
.status-chip { padding: 2px 10px; border-radius: 12px; background: #eef4ff; color: #1d4ed8; font-size: 12px; white-space: nowrap; }
.trace-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 6px 16px; margin: 12px 0; }
.trace-grid dt { font-size: 12px; color: var(--muted); }
.trace-grid dd { margin: 0; font-size: 13px; }
.block-note { background: #fff7e6; border: 1px solid #f5d08e; border-radius: 6px; padding: 6px 10px; font-size: 12px; color: #8a5a00; }
.receipt-block, .history-block { margin-top: 12px; }
.receipt-block h4, .history-block h4 { margin: 0 0 6px; font-size: 13px; color: #334155; }
.receipt-list, .history-list { margin: 0; padding-left: 16px; font-size: 12px; display: flex; flex-direction: column; gap: 4px; }
.receipt-list { list-style: none; padding-left: 0; }
.receipt-list li { display: flex; flex-wrap: wrap; gap: 8px; align-items: baseline; background: #f8fafc; border-radius: 6px; padding: 6px 8px; }
.receipt-type { font-weight: 600; color: #0f766e; }
.receipt-no { color: var(--brand); }
.receipt-note { color: var(--muted); flex-basis: 100%; }
.row-actions { margin-top: 12px; align-items: center; flex-wrap: wrap; }
.hint { font-size: 12px; color: var(--muted); }
.adjust-input { width: 140px; padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; }
.action-message { margin-top: 12px; padding: 10px 12px; background: #eff6ff; border: 1px solid #bfdbfe; border-radius: 8px; font-size: 13px; }
</style>
