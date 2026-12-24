import type {
  AccountStatusView,
  BootstrapResponse,
  EventInfo,
  NotificationConfig,
  NotificationState,
  Purchaser,
  RunnerSnapshot,
  TicketType,
} from '../types'

async function requestJSON<T>(url: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(url, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers || {}),
    },
    ...init,
  })
  const data = await resp.json().catch(() => ({}))
  if (!resp.ok || data.ok === false) {
    throw new Error(data.error || data.message || `请求失败（HTTP ${resp.status}）`)
  }
  return data as T
}

export const api = {
  bootstrap(): Promise<BootstrapResponse> {
    return requestJSON<BootstrapResponse>('/api/bootstrap')
  },

  sendSMS(phone: string, country = '86'): Promise<{ ok: boolean; message: string }> {
    return requestJSON('/api/auth/sms/send', {
      method: 'POST',
      body: JSON.stringify({ phone, country }),
    })
  },

  loginSMS(
    phone: string,
    code: string,
    country = '86'
  ): Promise<{ ok: boolean; account: AccountStatusView; message: string }> {
    return requestJSON('/api/auth/sms/login', {
      method: 'POST',
      body: JSON.stringify({ phone, code, country }),
    })
  },

  importCookie(
    cookieText: string
  ): Promise<{ ok: boolean; account: AccountStatusView; message: string }> {
    return requestJSON('/api/auth/cookie', {
      method: 'POST',
      body: JSON.stringify({ cookieText }),
    })
  },

  verifyAccount(): Promise<{ ok: boolean; account: AccountStatusView; message: string }> {
    return requestJSON('/api/auth/verify', { method: 'POST' })
  },

  logout(): Promise<{ ok: boolean; account: AccountStatusView; message: string }> {
    return requestJSON('/api/auth/logout', { method: 'POST' })
  },

  saveNotifications(
    cfg: NotificationConfig
  ): Promise<NotificationState & { ok: boolean; message: string }> {
    return requestJSON('/api/notifications', {
      method: 'PUT',
      body: JSON.stringify(cfg),
    })
  },

  testNotifications(
    cfg: NotificationConfig
  ): Promise<NotificationState & { ok: boolean; message: string }> {
    return requestJSON('/api/notifications/test', {
      method: 'POST',
      body: JSON.stringify(cfg),
    })
  },

  loadEvent(eventInput: string): Promise<{
    ok: boolean
    event: EventInfo
    tickets: TicketType[]
    purchasers: Purchaser[]
    purchaserInfo: string
    rttMs: number
  }> {
    return requestJSON('/api/events/load', {
      method: 'POST',
      body: JSON.stringify({ eventInput }),
    })
  },

  getPurchasers(): Promise<{
    ok: boolean
    loggedIn: boolean
    purchasers: Purchaser[]
    info: string
  }> {
    return requestJSON('/api/purchasers')
  },

  startRun(payload: {
    eventInput: string
    eventId: number
    eventName: string
    startTime: string
    intervalMs: number
    durationMinutes: number
    warmupSeconds: number
    advanceMs: number
    submitAtStart: boolean
    backoffOnRateLimit: boolean
    items: Array<{
      ticketTypeId: number
      ticketName: string
      quantity: number
      purchaserIds: number[]
      realnameAuth: boolean
      limit: number
      remainingQuota: number | null
    }>
  }): Promise<{ ok: boolean; message: string; run: RunnerSnapshot }> {
    return requestJSON('/api/run/start', {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },

  stopRun(): Promise<{ ok: boolean; message: string; run: RunnerSnapshot }> {
    return requestJSON('/api/run/stop', { method: 'POST' })
  },

  openRunStream(onSnapshot: (snap: RunnerSnapshot) => void): EventSource {
    const es = new EventSource('/api/run/stream')
    es.onmessage = (ev) => {
      try {
        const parsed = JSON.parse(ev.data) as RunnerSnapshot
        onSnapshot(parsed)
      } catch {
        // ignore malformed heartbeat
      }
    }
    return es
  },
}
