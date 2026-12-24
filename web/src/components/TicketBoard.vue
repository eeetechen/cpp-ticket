<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Purchaser, TicketAssignment, TicketType } from '../types'

interface DragPayload {
  source: 'pool' | 'ticket'
  purchaserId: number
  ticketId?: number
  index?: number
}

const props = defineProps<{
  loggedIn: boolean
  purchasers: Purchaser[]
  selectedTickets: TicketType[]
  assignments: Record<number, TicketAssignment>
}>()

const emit = defineEmits<{
  (e: 'update-assignment', ticketId: number, next: TicketAssignment): void
  (e: 'sync-to-others', sourceTicketId: number): void
}>()

const selectedPurchaserId = ref<number | null>(null)
const dragOverTicketId = ref<number | null>(null)
const dragPayload = ref<DragPayload | null>(null)
const toast = ref('')
let toastTimer: number | null = null

const purchaserMap = computed(() => {
  const map = new Map<number, Purchaser>()
  for (const p of props.purchasers) {
    map.set(p.id, p)
  }
  return map
})

function showToast(msg: string) {
  toast.value = msg
  if (toastTimer) {
    window.clearTimeout(toastTimer)
  }
  toastTimer = window.setTimeout(() => {
    toast.value = ''
    toastTimer = null
  }, 2600)
}

function getAssignment(ticket: TicketType): TicketAssignment {
  const existing = props.assignments[ticket.id]
  if (existing) {
    return existing
  }
  return { quantity: 1, purchaserIds: [] }
}

function ticketStatus(ticket: TicketType): { ready: boolean; text: string } {
  const a = getAssignment(ticket)
  const qty = a.quantity
  const count = a.purchaserIds.length
  if (ticket.remainingQuota !== null && ticket.remainingQuota < qty) {
    return { ready: false, text: `剩余额度不足（仅剩 ${ticket.remainingQuota} 张）` }
  }
  if (ticket.realnameAuth) {
    if (count === qty) {
      return { ready: true, text: `实名已就绪（${count}/${qty}）` }
    }
    if (count < qty) {
      return { ready: false, text: `还需拖入 ${qty - count} 位购票人` }
    }
    return { ready: false, text: `已拖入 ${count} 位，超过数量 ${qty}` }
  }
  if (count > qty) {
    return { ready: false, text: `已拖入 ${count} 位，超过数量 ${qty}` }
  }
  return { ready: true, text: '免实名 · 已就绪' }
}

function addPurchaser(ticket: TicketType, purchaserId: number) {
  if (!purchaserMap.value.has(purchaserId)) return
  const cur = getAssignment(ticket)
  if (cur.purchaserIds.includes(purchaserId)) {
    showToast(`该购票人已在「${ticket.name}」中`)
    return
  }
  const limit = Math.max(1, ticket.limit || 4)
  if (cur.purchaserIds.length >= limit) {
    showToast(`票档「${ticket.name}」每人限购 ${limit} 张`)
    return
  }
  const nextIds = [...cur.purchaserIds, purchaserId]
  const nextQty = Math.min(limit, Math.max(cur.quantity, nextIds.length))
  emit('update-assignment', ticket.id, { quantity: nextQty, purchaserIds: nextIds })
}

function removePurchaser(ticket: TicketType, purchaserId: number) {
  const cur = getAssignment(ticket)
  const before = cur.purchaserIds.length
  const nextIds = cur.purchaserIds.filter((id) => id !== purchaserId)
  let nextQty = cur.quantity
  if (ticket.realnameAuth && nextIds.length >= 1 && cur.quantity === before) {
    nextQty = nextIds.length
  }
  emit('update-assignment', ticket.id, { quantity: nextQty, purchaserIds: nextIds })
}

function clearPurchasers(ticket: TicketType) {
  const cur = getAssignment(ticket)
  emit('update-assignment', ticket.id, { quantity: cur.quantity, purchaserIds: [] })
}

function changeQuantity(ticket: TicketType, delta: number) {
  const cur = getAssignment(ticket)
  const limit = Math.max(1, ticket.limit || 4)
  const nextQty = Math.max(1, Math.min(limit, cur.quantity + delta))
  if (nextQty === cur.quantity) return
  emit('update-assignment', ticket.id, { quantity: nextQty, purchaserIds: [...cur.purchaserIds] })
}

function reorderPurchaser(ticket: TicketType, fromIdx: number, toIdx: number) {
  const cur = getAssignment(ticket)
  const list = [...cur.purchaserIds]
  if (fromIdx === toIdx || fromIdx < 0 || toIdx < 0 || fromIdx >= list.length || toIdx >= list.length) {
    return
  }
  const [moved] = list.splice(fromIdx, 1)
  list.splice(toIdx, 0, moved)
  emit('update-assignment', ticket.id, { quantity: cur.quantity, purchaserIds: list })
}

function onPoolDragStart(e: DragEvent, pid: number) {
  const payload: DragPayload = { source: 'pool', purchaserId: pid }
  dragPayload.value = payload
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'copy'
    e.dataTransfer.setData('text/plain', JSON.stringify(payload))
  }
}

function onAssignedDragStart(e: DragEvent, ticketId: number, pid: number, index: number) {
  e.stopPropagation()
  const payload: DragPayload = { source: 'ticket', ticketId, purchaserId: pid, index }
  dragPayload.value = payload
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'copyMove'
    e.dataTransfer.setData('text/plain', JSON.stringify(payload))
  }
}

function readDragPayload(e: DragEvent): DragPayload | null {
  if (dragPayload.value) return dragPayload.value
  try {
    const raw = e.dataTransfer?.getData('text/plain')
    if (raw) return JSON.parse(raw) as DragPayload
  } catch {
    // ignore
  }
  return null
}

function onZoneDragOver(e: DragEvent, ticketId: number) {
  e.preventDefault()
  if (e.dataTransfer) {
    e.dataTransfer.dropEffect = 'copy'
  }
  dragOverTicketId.value = ticketId
}

function onZoneDragLeave(e: DragEvent, ticketId: number) {
  const current = e.currentTarget as HTMLElement | null
  if (current && !current.contains(e.relatedTarget as Node | null)) {
    if (dragOverTicketId.value === ticketId) {
      dragOverTicketId.value = null
    }
  }
}

function onZoneDrop(e: DragEvent, ticket: TicketType) {
  e.preventDefault()
  dragOverTicketId.value = null
  const payload = readDragPayload(e)
  dragPayload.value = null
  if (!payload || !payload.purchaserId) return
  if (payload.source === 'ticket' && payload.ticketId === ticket.id) return
  addPurchaser(ticket, payload.purchaserId)
}

function onAssignedChipDrop(e: DragEvent, ticket: TicketType, toIdx: number) {
  const payload = readDragPayload(e)
  if (payload && payload.source === 'ticket' && payload.ticketId === ticket.id) {
    e.preventDefault()
    e.stopPropagation()
    dragOverTicketId.value = null
    dragPayload.value = null
    if (typeof payload.index === 'number') {
      reorderPurchaser(ticket, payload.index, toIdx)
    }
  }
}

function onDragEnd() {
  dragPayload.value = null
  dragOverTicketId.value = null
}

function onZoneClick(ticket: TicketType) {
  if (selectedPurchaserId.value === null) return
  addPurchaser(ticket, selectedPurchaserId.value)
}
</script>

<template>
  <div class="cpp-board-root">
    <!-- Draggable purchaser pool -->
    <div class="cpp-pool">
      <div class="cpp-pool__head">
        <span class="cpp-pool__title">常用购票人（可拖拽）</span>
        <span class="cpp-pool__hint">直接拖到下方票档右侧框中；也可点选后再点击右侧框填入</span>
      </div>

      <div v-if="!loggedIn" class="cpp-pool__empty">
        尚未登录。请先在首页「账号与通知」登录后，点击上方「刷新购票人」。
      </div>
      <div v-else-if="!purchasers.length" class="cpp-pool__empty">
        暂未读取到常用购票人。点击「刷新购票人」，或先在官方 CPP App 添加实名购票人。
      </div>
      <div v-else class="cpp-pool__list">
        <div
          v-for="p in purchasers"
          :key="p.id"
          class="cpp-purchaser-chip"
          :class="{ 'is-selected': selectedPurchaserId === p.id }"
          draggable="true"
          title="拖拽到下方票档右侧框，或点击选中后点击右侧框"
          @dragstart="onPoolDragStart($event, p.id)"
          @dragend="onDragEnd"
          @click="selectedPurchaserId = selectedPurchaserId === p.id ? null : p.id"
        >
          <span class="cpp-chip-grip">⋮⋮</span>
          <span>{{ p.label }}</span>
        </div>
      </div>
    </div>

    <div v-if="toast" class="cpp-alert cpp-alert--warn">{{ toast }}</div>

    <!-- Per-ticket boxes -->
    <div class="cpp-ticket-boxes">
      <div v-if="!selectedTickets.length" class="cpp-ticket-boxes__empty">
        请在上方选择票档（支持多选）。每多选一个票档，这里就会新增一个独立票档框，右侧框可直接拖入购票人。
      </div>

      <div
        v-for="ticket in selectedTickets"
        :key="ticket.id"
        class="cpp-ticket-box"
        :class="ticketStatus(ticket).ready ? 'cpp-ticket-box--ready' : 'cpp-ticket-box--warn'"
      >
        <!-- Left: ticket details & independent quantity stepper -->
        <div class="cpp-ticket-box__left">
          <div class="cpp-ticket-box__title-row">
            <span class="cpp-ticket-box__name">{{ ticket.name || `票档 ${ticket.id}` }}</span>
            <span v-if="ticket.square" class="cpp-ticket-tag">{{ ticket.square }}</span>
            <span
              class="cpp-ticket-tag"
              :class="ticket.realnameAuth ? 'cpp-ticket-tag--realname' : 'cpp-ticket-tag--free'"
            >
              {{ ticket.realnameAuth ? '需实名' : '免实名' }}
            </span>
          </div>

          <div class="cpp-ticket-box__meta">
            <span class="cpp-ticket-box__price">¥{{ (ticket.price / 100).toFixed(2) }}</span>
            <span>余票 {{ ticket.remainder }}</span>
            <span>
              {{
                ticket.purchaseNum
                  ? `限购 ${ticket.purchaseNum} 张${ticket.lockNum ? `（已锁 ${ticket.lockNum}）` : ''}`
                  : '不限购'
              }}
            </span>
            <span>开售 {{ ticket.sellStartText || '未公布 / 即时' }}</span>
          </div>

          <div class="cpp-ticket-box__controls">
            <div class="cpp-qty-wrap">
              <span>数量</span>
              <div class="cpp-qty-stepper">
                <button
                  type="button"
                  class="cpp-qty-btn"
                  :disabled="getAssignment(ticket).quantity <= 1"
                  @click="changeQuantity(ticket, -1)"
                >
                  −
                </button>
                <span class="cpp-qty-val">{{ getAssignment(ticket).quantity }}</span>
                <button
                  type="button"
                  class="cpp-qty-btn"
                  :disabled="getAssignment(ticket).quantity >= (ticket.limit || 4)"
                  @click="changeQuantity(ticket, 1)"
                >
                  +
                </button>
              </div>
            </div>

            <span
              class="cpp-ticket-box__status"
              :class="
                ticketStatus(ticket).ready
                  ? 'cpp-ticket-box__status--ok'
                  : 'cpp-ticket-box__status--warn'
              "
            >
              {{ ticketStatus(ticket).text }}
            </span>
          </div>
        </div>

        <!-- Right: drag-and-drop purchaser drop zone -->
        <div
          class="cpp-drop-zone"
          :class="{
            'is-dragover': dragOverTicketId === ticket.id,
            'is-clickable': selectedPurchaserId !== null,
          }"
          @dragenter.prevent="dragOverTicketId = ticket.id"
          @dragover="onZoneDragOver($event, ticket.id)"
          @dragleave="onZoneDragLeave($event, ticket.id)"
          @drop="onZoneDrop($event, ticket)"
          @click="onZoneClick(ticket)"
        >
          <div class="cpp-drop-zone__head">
            <span>
              {{ ticket.realnameAuth ? '实名购票人' : '购票人（可选）' }} ·
              {{ getAssignment(ticket).purchaserIds.length }}/{{ getAssignment(ticket).quantity }}
            </span>
            <div class="cpp-drop-zone__actions">
              <button
                v-if="selectedTickets.length > 1 && getAssignment(ticket).purchaserIds.length > 0"
                type="button"
                class="cpp-zone-link"
                @click.stop="emit('sync-to-others', ticket.id)"
              >
                同步到其他票档
              </button>
              <button
                v-if="getAssignment(ticket).purchaserIds.length > 0"
                type="button"
                class="cpp-zone-link"
                @click.stop="clearPurchasers(ticket)"
              >
                清空
              </button>
            </div>
          </div>

          <div class="cpp-drop-zone__items">
            <div
              v-if="!getAssignment(ticket).purchaserIds.length"
              class="cpp-drop-zone__placeholder"
            >
              {{
                selectedPurchaserId !== null
                  ? '点击此处放入已选中的购票人'
                  : ticket.realnameAuth
                    ? '将上方购票人直接拖入此框'
                    : '免实名票档，可留空或拖入购票人'
              }}
            </div>
            <div
              v-for="(pid, idx) in getAssignment(ticket).purchaserIds"
              :key="pid"
              class="cpp-assigned-chip"
              draggable="true"
              @dragstart="onAssignedDragStart($event, ticket.id, pid, idx)"
              @dragover.prevent
              @drop="onAssignedChipDrop($event, ticket, idx)"
              @dragend="onDragEnd"
              @click.stop
            >
              <span class="cpp-assigned-chip__idx">{{ idx + 1 }}</span>
              <span>{{ purchaserMap.get(pid)?.label || `购票人 ${pid}` }}</span>
              <button
                type="button"
                class="cpp-assigned-chip__remove"
                title="移除该购票人"
                @click.stop="removePurchaser(ticket, pid)"
              >
                ×
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
