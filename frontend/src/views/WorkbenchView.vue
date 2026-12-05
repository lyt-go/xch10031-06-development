<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
            <template v-if="meta.key === 'rehab_plan'">
              <button
                class="link"
                type="button"
                :data-testid="`settle-${row.id}`"
                @click="openSettlement(row)"
              >
                提交分段结算
              </button>
              <RouterLink
                class="link"
                :to="`/rehab_plan/${row.id}/settlements`"
                :data-testid="`settlements-${row.id}`"
              >
                查看分段核销
              </RouterLink>
            </template>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showSettlement" class="modal-backdrop" data-testid="settlement-modal">
      <form class="modal" @submit.prevent="submitSettlement">
        <h3>从灾后恢复提交分段结算</h3>
        <p class="page-desc">方案 #{{ settlementPlan?.id }} ｜ {{ settlementPlan?.恢复区域 }} ｜ 当前状态 {{ settlementPlan?.status }}</p>
        <label class="create-field">
          <span>恢复阶段</span>
          <input v-model="settlementValues['恢复阶段']" data-testid="settlement-阶段" required />
        </label>
        <label class="create-field">
          <span>实际工程额（元）</span>
          <input v-model="settlementValues['实际工程额']" data-testid="settlement-工程额" required placeholder="如 30000 或 3万" />
        </label>
        <label class="create-field">
          <span>核准可付金额（留空则等于实际工程额）</span>
          <input v-model="settlementValues['核准可付金额']" data-testid="settlement-核准" />
        </label>
        <label class="create-field">
          <span>经办人</span>
          <input v-model="settlementValues['经办人']" data-testid="settlement-经办人" />
        </label>
        <label class="create-field">
          <span>请求号（断线重提同一笔时复用，防止重复生成凭条）</span>
          <input v-model="settlementValues['请求号']" data-testid="settlement-请求号" />
        </label>
        <p v-if="settlementError" class="error-text">{{ settlementError }}</p>
        <div class="page-actions">
          <button class="btn" type="button" @click="closeSettlement">取消</button>
          <button class="btn primary" data-testid="submit-settlement" type="submit" :disabled="submittingSettlement">
            {{ submittingSettlement ? '提交中…' : '生成财务凭条' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { RouterLink } from 'vue-router'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
  submitSettlement as submitPlanSettlement,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

const showSettlement = ref(false)
const submittingSettlement = ref(false)
const settlementError = ref('')
const settlementPlan = ref<EntryRow | null>(null)
const settlementValues = ref<Record<string, string>>({})

function openSettlement(row: EntryRow) {
  settlementPlan.value = row
  settlementValues.value = {
    恢复阶段: '',
    实际工程额: '',
    核准可付金额: '',
    经办人: String(row.负责人 ?? ''),
    请求号: `REQ-${row.id}-${Date.now()}`,
  }
  settlementError.value = ''
  showSettlement.value = true
}

function closeSettlement() {
  showSettlement.value = false
  submittingSettlement.value = false
}

async function submitSettlement() {
  if (!settlementPlan.value) return
  submittingSettlement.value = true
  settlementError.value = ''
  try {
    const values = Object.fromEntries(
      Object.entries(settlementValues.value).filter(([, value]) => String(value).trim()),
    )
    const result = await submitPlanSettlement(Number(settlementPlan.value.id), values)
    if (!result.ok) throw new Error(result.message)
    showSettlement.value = false
    errorMessage.value = result.message
    await reload()
  } catch (error) {
    settlementError.value = error instanceof Error ? error.message : '提交分段结算失败'
  } finally {
    submittingSettlement.value = false
  }
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
