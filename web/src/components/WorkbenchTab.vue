<script setup lang="ts">
import { computed, nextTick, reactive, ref, watch } from 'vue'
import { api } from '../api/client'
import TicketBoard from './TicketBoard.vue'
import type {
  AccountStatusView,
  AppLimits,
  EventInfo,
  Purchaser,
  RunnerSnapshot,
  TicketAssignment,
  TicketType,
} from '../types'

const props = defineProps<{
  account: AccountStatusView
  limits: AppLimits
  settings: Record<string, unknown>
  run: RunnerSnapshot
  userTicketsUrl: string
  purchasers: Purchaser[]
  purchaserInfo: string
}>()

const emit = defineEmits<{
  (e: 'purchasers-updated', list: Purchaser[], info: string): void
  (e: 'run-updated', snap: RunnerSnapshot): void
}>()

const eventInput = ref(String(props.settings.event || ''))
const loadedEvent = ref<EventInfo | null>(null)
const tickets = ref<TicketType[]>([])
const selectedTicketIds = ref<number[]>([])
const assignments = reactive<Record<number, TicketAssignment>>({})
const lastLoadRttMs = ref<number | null>(null)

const eventBusy = ref(false)
const eventFeedback = ref<{ type: 'ok' | 'err'; text: string } | null>(null)
const purchaserBusy = ref(false)
const runBusy = ref(false)
const runFeedback = ref<{ type: 'ok' | 'err' | 'warn'; text: string } | null>(null)

const startTime = ref(String(props.settings.start_time || ''))
const intervalMs = ref<number>(
  Number(props.settings.interval_ms) || props.limits.defaultIntervalMs || 300
)
const durationMinutes = ref<number>(
  Number(props.settings.duration_minutes) || props.limits.defaultDurationMinutes || 20
)
const warmupSeconds = ref<number>(
  props.settings.warmup_seconds !== undefined
    ? Number(props.settings.warmup_seconds)
    : props.limits.defaultWarmupSeconds
)
const advanceMs = ref<number>(
  props.settings.advance_ms !== undefined
    ? Number(props.settings.advance_ms)
    : props.limits.defaultAdvanceMs
)
const submitAtStart = ref<boolean>(
  props.settings.submit_at_start !== undefined ? Boolean(props.settings.submit_at_start) : true
)
const backoffOnRateLimit = ref<boolean>(Boolean(props.settings.backoff_on_rate_limit || false))

const logEl = ref<HTMLElement | null>(null)

watch(
  () => props.settings,
  (s) => {
    if (!eventInput.value && s.event) eventInput.value = String(s.event)
    if (!startTime.value && s.start_time) startTime.value = String(s.start_time)
    if (s.interval_ms) intervalMs.value = Number(s.interval_ms)
    if (s.duration_minutes) durationMinutes.value = Number(s.duration_minutes)
    if (s.warmup_seconds !== undefined) warmupSeconds.value = Number(s.warmup_seconds)
    if (s.advance_ms !== undefined) advanceMs.value = Number(s.advance_ms)
    if (s.submit_at_start !== undefined) submitAtStart.value = Boolean(s.submit_at_start)
    if (s.backoff_on_rate_limit !== undefined)
      backoffOnRateLimit.value = Boolean(s.backoff_on_rate_limit)
  },
  { deep: true }
)

// Clean assigned purchasers if purchaser list refreshes or user logs out
watch(
  () => props.purchasers,
  (list) => {
    const allowed = new Set(list.map((p) => p.id))
    for (const tidStr of Object.keys(assignments)) {
      const tid = Number(tidStr)
      const cur = assignments[tid]
      if (cur) {
        assignments[tid] = {
          quantity: cur.quantity,
          purchaserIds: cur.purchaserIds.filter((id) => allowed.has(id)),
        }
      }
    }
  }
)

// Auto-scroll log viewer when new log lines arrive
watch(
  () => props.run.logLen,
  async () => {
    await nextTick()
    if (logEl.value) {
      logEl.value.scrollTop = logEl.value.scrollHeight
    }
  }
)

const selectedTickets = computed(() => {
  const byId = new Map(tickets.value.map((t) => [t.id, t]))
  return selectedTicketIds.value
    .map((id) => byId.get(id))
    .filter((t): t is TicketType => Boolean(t))
})

function ensureAssignment(ticket: TicketType) {
  if (!assignments[ticket.id]) {
    assignments[ticket.id] = { quantity: 1, purchaserIds: [] }
  }
}

function toggleTicket(ticket: TicketType) {
  const idx = selectedTicketIds.value.indexOf(ticket.id)
  if (idx >= 0) {
    selectedTicketIds.value.splice(idx, 1)
  } else {
    selectedTicketIds.value.push(ticket.id)
    ensureAssignment(ticket)
  }
  maybeAutoFillStartTime(false)
}

function maybeAutoFillStartTime(force: boolean) {
  if (!force && startTime.value.trim()) return
  const starts = selectedTickets.value.map((t) => t.sellStartMs).filter((ms) => ms > 0)
  if (!starts.length) return
  const earliest = Math.min(...starts)
  const target = selectedTickets.value.find((t) => t.sellStartMs === earliest)
  if (target?.sellStartText) {
    startTime.value = target.sellStartText
  }
}

function onUpdateAssignment(ticketId: number, next: TicketAssignment) {
  assignments[ticketId] = next
}

function onSyncToOthers(sourceTicketId: number) {
  const src = assignments[sourceTicketId]
  if (!src || !src.purchaserIds.length) return
  for (const t of selectedTickets.value) {
    if (t.id === sourceTicketId) continue
    const limit = Math.max(1, t.limit || 4)
    const copied = src.purchaserIds.slice(0, limit)
    assignments[t.id] = {
      quantity: Math.max(1, Math.min(limit, copied.length)),
      purchaserIds: copied,
    }
  }
}

async function onLoadEvent() {
  eventFeedback.value = null
  eventBusy.value = true
  try {
    const prevEventId = loadedEvent.value?.id || 0
    const res = await api.loadEvent(eventInput.value)
    loadedEvent.value = res.event
    tickets.value = res.tickets || []
    lastLoadRttMs.value = res.rttMs
    emit('purchasers-updated', res.purchasers || [], res.purchaserInfo || '')

    const allowed = new Set(tickets.value.map((t) => t.id))
    const preserved = selectedTicketIds.value.filter((id) => allowed.has(id))
    if (preserved.length) {
      selectedTicketIds.value = preserved
    } else if (tickets.value.length) {
      selectedTicketIds.value = [tickets.value[0].id]
    } else {
      selectedTicketIds.value = []
    }
    for (const t of selectedTickets.value) {
      ensureAssignment(t)
    }
    maybeAutoFillStartTime(prevEventId !== res.event.id)

    eventFeedback.value = {
      type: 'ok',
      text: `已加载 ${res.event.name}，共 ${tickets.value.length} 个票档（可多选，实测 RTT ${res.rttMs.toFixed(1)}ms）。`,
    }
  } catch (err) {
    eventFeedback.value = { type: 'err', text: (err as Error).message }
  } finally {
    eventBusy.value = false
  }
}

async function onRefreshPurchasers() {
  purchaserBusy.value = true
  try {
    const res = await api.getPurchasers()
    emit('purchasers-updated', res.purchasers || [], res.info || '')
  } catch (err) {
    emit('purchasers-updated', [], `读取购票人失败：${(err as Error).message}`)
  } finally {
    purchaserBusy.value = false
  }
}

const summary = computed(() => {
  const list = selectedTickets.value
  if (!list.length) {
    return null
  }
  let totalCount = 0
  let totalCents = 0
  let anyRealname = false
  const quotaIssues: string[] = []
  const realnameIssues: string[] = []
  const excessIssues: string[] = []

  const rows = list.map((t) => {
    const a = assignments[t.id] || { quantity: 1, purchaserIds: [] }
    const qty = a.quantity
    const pids = a.purchaserIds
    totalCount += qty
    totalCents += t.price * qty
    if (t.remainingQuota !== null && t.remainingQuota < qty) {
      quotaIssues.push(`${t.name} 剩余额度 ${t.remainingQuota} 张`)
    }
    if (t.realnameAuth) {
      anyRealname = true
      if (pids.length !== qty) {
        realnameIssues.push(`${t.name} 需 ${qty} 位（已拖入 ${pids.length} 位）`)
      }
    } else if (pids.length > qty) {
      excessIssues.push(`${t.name} 已拖入 ${pids.length} 位超过数量 ${qty}`)
    }
    return {
      ticket: t,
      qty,
      pidsCount: pids.length,
      subtotal: (t.price * qty) / 100,
    }
  })

  let badgeOk = true
  let badgeText = ''
  if (quotaIssues.length) {
    badgeOk = false
    badgeText = '限购额度不足：' + quotaIssues.join('；')
  } else if (realnameIssues.length) {
    badgeOk = false
    badgeText = '实名购票人未就绪：' + realnameIssues.join('；')
  } else if (excessIssues.length) {
    badgeOk = false
    badgeText = '购票人数量超出：' + excessIssues.join('；')
  } else if (anyRealname) {
    badgeOk = true
    badgeText = `实名购票人已就绪（共 ${rows.length} 个票档 / ${totalCount} 张）`
  } else {
    badgeOk = true
    badgeText = '非实名票档 · 配置就绪'
  }

  return {
    rows,
    totalCount,
    totalYuan: (totalCents / 100).toFixed(2),
    badgeOk,
    badgeText,
  }
})

const aggregateMetrics = computed(() => {
  const tasks = props.run.tasks || []
  let attempts = 0
  let congestion = 0
  let soldOut = 0
  let lastRtt = 0
  let rttSum = 0
  let rttCount = 0
  let clockSource = 'local'
  let clockOffsetMs = 0

  for (const t of tasks) {
    if (!t.metrics) continue
    attempts += t.metrics.attempts || 0
    congestion += t.metrics.congestionCount || 0
    soldOut += t.metrics.soldOutCount || 0
    if (t.metrics.lastRttMs > 0) {
      lastRtt = t.metrics.lastRttMs
    }
    if (t.metrics.avgRttMs > 0) {
      rttSum += t.metrics.avgRttMs
      rttCount++
    }
    if (t.metrics.clockSource) {
      clockSource = t.metrics.clockSource
      clockOffsetMs = t.metrics.clockOffsetMs || 0
    }
  }
  return {
    attempts,
    congestion,
    soldOut,
    lastRttMs: lastRtt,
    avgRttMs: rttCount > 0 ? rttSum / rttCount : 0,
    clockSource,
    clockOffsetMs,
  }
})

async function onStart() {
  runFeedback.value = null
  runBusy.value = true
  try {
    const items = selectedTickets.value.map((t) => {
      const a = assignments[t.id] || { quantity: 1, purchaserIds: [] }
      return {
        ticketTypeId: t.id,
        ticketName: t.name,
        quantity: a.quantity,
        purchaserIds: [...a.purchaserIds],
        realnameAuth: t.realnameAuth,
        limit: t.limit,
        remainingQuota: t.remainingQuota,
      }
    })
    const res = await api.startRun({
      eventInput: eventInput.value,
      eventId: loadedEvent.value?.id || 0,
      eventName: loadedEvent.value?.name || '',
      startTime: startTime.value,
      intervalMs: Number(intervalMs.value),
      durationMinutes: Number(durationMinutes.value),
      warmupSeconds: Number(warmupSeconds.value),
      advanceMs: Number(advanceMs.value),
      submitAtStart: submitAtStart.value,
      backoffOnRateLimit: backoffOnRateLimit.value,
      items,
    })
    emit('run-updated', res.run)
    runFeedback.value = { type: 'ok', text: res.message }
  } catch (err) {
    runFeedback.value = { type: 'err', text: (err as Error).message }
  } finally {
    runBusy.value = false
  }
}

async function onStop() {
  runFeedback.value = null
  try {
    const res = await api.stopRun()
    emit('run-updated', res.run)
    runFeedback.value = { type: 'warn', text: res.message }
  } catch (err) {
    runFeedback.value = { type: 'err', text: (err as Error).message }
  }
}

function taskStateLabel(state: string): string {
  const map: Record<string, string> = {
    running: '进行中',
    success: '下单成功',
    uncertain: '结果不确定',
    blocked: '需人工处理',
    failed: '未抢到',
    stopped: '已停止',
  }
  return map[state] || state
}

function runStateLabel(state: string): string {
  const map: Record<string, string> = {
    running: '正在运行',
    success: '下单成功',
    uncertain: '订单结果不确定',
    blocked: '需要人工处理',
    failed: '未抢到 / 运行结束',
    stopped: '已停止',
    idle: '尚未开始',
  }
  return map[state] || state
}
</script>

<template>
  <div class="cpp-grid-2">
    <!-- Left Column: Event, Multi-select Tickets & Drag-and-Drop Purchaser Board -->
    <section class="cpp-panel">
      <h2 class="cpp-section-title">1. 场次、票档与购票人</h2>

      <div class="cpp-row">
        <div class="cpp-field">
          <label for="event-input">活动链接或 ID</label>
          <input
            id="event-input"
            v-model="eventInput"
            class="cpp-input"
            type="text"
            placeholder="7454 或 https://cp.allcpp.cn/#/ticket/detail?event=7454"
            @keyup.enter="onLoadEvent"
          />
        </div>
        <button
          type="button"
          class="cpp-btn cpp-btn--primary"
          :disabled="eventBusy"
          @click="onLoadEvent"
        >
          {{ eventBusy ? '加载中…' : '加载活动' }}
        </button>
      </div>

      <div
        v-if="eventFeedback"
        class="cpp-alert"
        :class="eventFeedback.type === 'ok' ? 'cpp-alert--ok' : 'cpp-alert--err'"
      >
        {{ eventFeedback.text }}
      </div>

      <div v-if="!loadedEvent" class="cpp-event-card cpp-event-card--empty">
        粘贴活动链接或 ID 后点击「加载活动」。
      </div>
      <div v-else class="cpp-event-card">
        <img v-if="loadedEvent.logoUrl" class="cpp-event__cover" :src="loadedEvent.logoUrl" alt="" />
        <div class="cpp-event-card__body">
          <div class="cpp-kicker">{{ loadedEvent.typeName || '同人活动' }}</div>
          <h3>{{ loadedEvent.name }}</h3>
          <div class="cpp-event-meta">{{ loadedEvent.dateRange }}</div>
          <div class="cpp-event-meta">{{ loadedEvent.place }}</div>
          <div v-if="loadedEvent.description" class="cpp-field-hint">
            {{ loadedEvent.description }}
          </div>
          <div class="cpp-event-links">
            <a :href="loadedEvent.detailUrl" target="_blank" rel="noreferrer">
              打开 CPP 官方页面 ↗
            </a>
          </div>
        </div>
      </div>

      <!-- Multi-select ticket picker -->
      <div v-if="tickets.length" class="cpp-ticket-picker">
        <div class="cpp-ticket-picker__head">
          <span>票档（点击多选，每多选一个下方即新增一个独立票档框）</span>
          <span>已选 {{ selectedTicketIds.length }}/{{ tickets.length }}</span>
        </div>
        <div class="cpp-ticket-pills">
          <button
            v-for="t in tickets"
            :key="t.id"
            type="button"
            class="cpp-ticket-pill"
            :class="{ 'is-selected': selectedTicketIds.includes(t.id) }"
            @click="toggleTicket(t)"
          >
            <span>{{ selectedTicketIds.includes(t.id) ? '✓' : '+' }}</span>
            <span>{{ t.label }}</span>
          </button>
        </div>
      </div>

      <div class="cpp-row cpp-row--between">
        <span class="cpp-field-hint">{{ purchaserInfo }}</span>
        <button
          type="button"
          class="cpp-btn cpp-btn--sm"
          :disabled="purchaserBusy"
          @click="onRefreshPurchasers"
        >
          {{ purchaserBusy ? '刷新中…' : '刷新购票人' }}
        </button>
      </div>

      <TicketBoard
        :logged-in="account.loggedIn"
        :purchasers="purchasers"
        :selected-tickets="selectedTickets"
        :assignments="assignments"
        @update-assignment="onUpdateAssignment"
        @sync-to-others="onSyncToOthers"
      />
    </section>

    <!-- Right Column: Run Strategy, Controls, Live Telemetry & SSE Logs -->
    <section class="cpp-panel">
      <div class="cpp-section-title">
        <span>2. 开售策略与执行</span>
        <span class="cpp-badge cpp-badge--accent">通道拥挤不退避 · 固定间隔</span>
      </div>

      <!-- Order Summary -->
      <div v-if="!summary" class="cpp-summary-card">
        <div class="cpp-field-hint">
          请在左侧加载活动并选择一个或多个票档（每选一个新增一个票档框），拖入购票人后此处会实时汇总待下单信息。
        </div>
      </div>
      <div v-else class="cpp-summary-card">
        <div class="cpp-summary-card__head">
          <strong>
            {{ loadedEvent?.name || '已选活动' }} ·
            {{
              summary.rows.length === 1
                ? `${summary.rows[0].ticket.name} × ${summary.rows[0].qty}`
                : `同时抢 ${summary.rows.length} 个票档（共 ${summary.totalCount} 张）`
            }}
          </strong>
          <span class="cpp-summary-card__price">合计 ¥{{ summary.totalYuan }}</span>
        </div>
        <ul v-if="summary.rows.length > 1" class="cpp-summary-card__list">
          <li v-for="r in summary.rows" :key="r.ticket.id">
            {{ r.ticket.name }} × {{ r.qty }}（¥{{ r.subtotal.toFixed(2) }}
            <template v-if="r.ticket.realnameAuth || r.pidsCount > 0">
              · 购票人 {{ r.pidsCount }}/{{ r.qty }}
            </template>
            ）
          </li>
        </ul>
        <div class="cpp-summary-card__meta">
          下单通道：原生 App 支付宝下单（仅建单，成功后在官方 App「待付款」手动付款）
        </div>
        <span class="cpp-badge" :class="summary.badgeOk ? 'cpp-badge--ok' : 'cpp-badge--warn'">
          {{ summary.badgeText }}
        </span>
      </div>

      <!-- Timing & Mode -->
      <div class="cpp-row">
        <div class="cpp-field" style="flex: 2">
          <label for="start-time">开售时间（北京时间 UTC+8，精确到毫秒）</label>
          <input
            id="start-time"
            v-model="startTime"
            class="cpp-input"
            type="text"
            placeholder="2026-12-24 20:00:00.000；留空按票档时间或立即运行"
          />
        </div>
      </div>

      <div class="cpp-row cpp-row--center">
        <label class="cpp-check">
          <input v-model="submitAtStart" type="checkbox" />
          开售瞬间直接提交（取消勾选则先轮询余票 / 回流模式）
        </label>
        <label class="cpp-check">
          <input v-model="backoffOnRateLimit" type="checkbox" />
          仅在 HTTP 429 限流时短暂退避（通道拥挤始终不退避）
        </label>
      </div>

      <div class="cpp-grid-4">
        <div class="cpp-field">
          <label for="interval-ms">重试间隔 (ms)</label>
          <input
            id="interval-ms"
            v-model.number="intervalMs"
            class="cpp-input"
            type="number"
            :min="limits.minIntervalMs"
            :max="limits.maxIntervalMs"
            step="50"
          />
          <span class="cpp-field-hint">最小 {{ limits.minIntervalMs }}ms</span>
        </div>

        <div class="cpp-field">
          <label for="advance-ms">提前发射 (ms)</label>
          <input
            id="advance-ms"
            v-model.number="advanceMs"
            class="cpp-input"
            type="number"
            min="0"
            :max="limits.maxAdvanceMs"
            step="10"
          />
          <span class="cpp-field-hint">
            {{ lastLoadRttMs ? `实测 RTT ${lastLoadRttMs.toFixed(0)}ms` : '补偿网络延迟' }}
          </span>
        </div>

        <div class="cpp-field">
          <label for="warmup-sec">开售前复检 (秒)</label>
          <input
            id="warmup-sec"
            v-model.number="warmupSeconds"
            class="cpp-input"
            type="number"
            min="0"
            :max="limits.maxWarmupSeconds"
          />
          <span class="cpp-field-hint">预热 TLS 长连接</span>
        </div>

        <div class="cpp-field">
          <label for="duration-min">最长运行 (分钟)</label>
          <input
            id="duration-min"
            v-model.number="durationMinutes"
            class="cpp-input"
            type="number"
            min="1"
            :max="limits.maxDurationMinutes"
          />
          <span class="cpp-field-hint">上限 {{ limits.maxDurationMinutes }} 分钟</span>
        </div>
      </div>

      <!-- Start / Stop -->
      <div class="cpp-row">
        <button
          type="button"
          class="cpp-btn cpp-btn--primary cpp-btn--lg"
          :disabled="runBusy || run.state === 'running'"
          @click="onStart"
        >
          开始抢票
        </button>
        <button
          type="button"
          class="cpp-btn cpp-btn--stop cpp-btn--lg"
          :disabled="run.state !== 'running'"
          @click="onStop"
        >
          停止
        </button>
      </div>

      <div
        v-if="runFeedback"
        class="cpp-alert"
        :class="{
          'cpp-alert--ok': runFeedback.type === 'ok',
          'cpp-alert--warn': runFeedback.type === 'warn',
          'cpp-alert--err': runFeedback.type === 'err',
        }"
      >
        {{ runFeedback.text }}
      </div>

      <!-- Live Run Status -->
      <div
        class="cpp-run-status"
        :class="{
          'cpp-run-status--running': run.state === 'running',
          'cpp-run-status--success': run.state === 'success',
          'cpp-run-status--error':
            run.state === 'failed' || run.state === 'blocked' || run.state === 'uncertain',
        }"
      >
        <div class="cpp-run-status__line">
          <span
            class="cpp-dot"
            :class="{
              'cpp-dot--run': run.state === 'running',
              'cpp-dot--ok': run.state === 'success',
              'cpp-dot--warn': run.state === 'uncertain',
              'cpp-dot--err': run.state === 'failed' || run.state === 'blocked',
              'cpp-dot--off': run.state === 'idle' || run.state === 'stopped',
            }"
          />
          <span>
            <strong>{{ runStateLabel(run.state) }}</strong>
            <template v-if="run.state === 'running'">
              ：Go 并发引擎运行中，实时推送日志，请勿关闭程序。
            </template>
            <template v-else-if="run.result?.message"> ：{{ run.result.message }} </template>
            <template v-else-if="run.state === 'idle'">
              ：选择场次、多选票档并拖入购票人后点击「开始抢票」。
            </template>
          </span>
        </div>

        <div v-if="run.tasks.length > 1" class="cpp-task-chips">
          <span
            v-for="task in run.tasks"
            :key="task.ticketTypeId"
            class="cpp-task-chip"
            :class="{
              'cpp-task-chip--run': task.state === 'running',
              'cpp-task-chip--ok': task.state === 'success',
              'cpp-task-chip--err':
                task.state === 'failed' || task.state === 'blocked' || task.state === 'uncertain',
            }"
          >
            {{ task.ticketName }} · {{ taskStateLabel(task.state) }}
          </span>
        </div>
      </div>

      <!-- Live Telemetry Strip -->
      <div v-if="run.tasks.length > 0" class="cpp-telemetry">
        <div class="cpp-metric-card">
          <span class="cpp-metric-card__label">提交次数</span>
          <span class="cpp-metric-card__value">{{ aggregateMetrics.attempts }}</span>
        </div>
        <div class="cpp-metric-card">
          <span class="cpp-metric-card__label">通道拥挤（不退避）</span>
          <span class="cpp-metric-card__value">{{ aggregateMetrics.congestion }}</span>
        </div>
        <div class="cpp-metric-card">
          <span class="cpp-metric-card__label">最近 / 平均 RTT</span>
          <span class="cpp-metric-card__value">
            {{ aggregateMetrics.lastRttMs.toFixed(0) }} / {{ aggregateMetrics.avgRttMs.toFixed(0) }}ms
          </span>
        </div>
        <div class="cpp-metric-card">
          <span class="cpp-metric-card__label">时钟校准</span>
          <span class="cpp-metric-card__value">
            {{ aggregateMetrics.clockSource.toUpperCase() }}
            {{ aggregateMetrics.clockOffsetMs >= 0 ? '+' : ''
            }}{{ aggregateMetrics.clockOffsetMs.toFixed(0) }}ms
          </span>
        </div>
      </div>

      <!-- Result cards -->
      <template v-for="res in run.results" :key="`${res.ticketTypeId}-${res.state}`">
        <div v-if="res.success" class="cpp-alert cpp-alert--ok">
          <div>
            <strong>
              🎉 {{ run.results.length > 1 ? `【${res.ticketName}】` : '' }}原生 App 下单成功
            </strong>
          </div>
          <div v-if="res.orderId">
            订单号：<code>{{ res.orderId }}</code>
          </div>
          <div>
            请立刻打开手机官方 CPP App →「我的票单」→「待付款」核对场次并完成支付；本工具不会自动付款。
          </div>
          <div>
            网页端核对：
            <a :href="userTicketsUrl" target="_blank" rel="noreferrer">打开 CPP 我的票单 ↗</a>
          </div>
        </div>
        <div v-else-if="res.state === 'uncertain'" class="cpp-alert cpp-alert--err">
          ⚠️
          <strong>
            {{ run.results.length > 1 ? `【${res.ticketName}】` : '' }}下单结果不确定
          </strong>
          。请不要重复提交，立刻打开官方 CPP App「我的票单 → 待付款」核实是否已经生成订单；如已生成请立即支付。
        </div>
        <div v-else-if="res.state === 'blocked'" class="cpp-alert cpp-alert--err">
          ⛔
          <strong>
            {{ run.results.length > 1 ? `【${res.ticketName}】` : '' }}平台要求完成人机校验或答题
          </strong>
          。本工具不会自动破解验证码也不会代答，请到官方 CPP App / 官网手动完成后再试。
        </div>
      </template>

      <!-- Live SSE Log Console -->
      <div class="cpp-field">
        <label>实时运行日志（SSE 推送）</label>
        <pre ref="logEl" class="cpp-log-box"><template v-if="run.logs">{{ run.logs }}</template><span v-else class="cpp-log-empty">启动抢票后，实时日志会显示在这里…</span></pre>
      </div>
    </section>
  </div>
</template>
