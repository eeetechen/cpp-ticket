export interface AccountStatusView {
  loggedIn: boolean
  userId: number
  nickname: string
  maskedAccount: string
  accountStatus: number
  verified: boolean
  needsQuiz: boolean
}

export interface NotificationConfig {
  local_enabled: boolean
  sound: boolean
  events: string[]
  bark_token: string
  serverchan_key: string
  pushplus_token: string
  ntfy_url: string
  ntfy_username: string
  ntfy_password: string
  telegram_bot_token: string
  telegram_chat_id: string
  telegram_http_proxy: string
}

export interface NotificationState {
  config: NotificationConfig
  summary: string
  remotes: string[]
  issues: string[]
}

export interface EventInfo {
  id: number
  name: string
  typeId: number
  typeName: string
  shortName: string
  city: string
  area: string
  venue: string
  address: string
  startMs: number
  endMs: number
  dateRange: string
  place: string
  logoUrl: string
  description: string
  detailUrl: string
}

export interface TicketType {
  id: number
  name: string
  price: number
  priceYuan: string
  description: string
  remainder: number
  purchaseNum: number
  lockNum: number
  limit: number
  remainingQuota: number | null
  sellStartMs: number
  sellStartText: string
  sellEndMs: number
  realnameAuth: boolean
  square: string
  ticketMainId: number
  enabled: number
  label: string
}

export interface Purchaser {
  id: number
  realname: string
  idcard: string
  mobile: string
  label: string
}

export interface TicketAssignment {
  quantity: number
  purchaserIds: number[]
}

export interface TaskMetrics {
  attempts: number
  congestionCount: number
  soldOutCount: number
  lastRttMs: number
  avgRttMs: number
  clockSource: string
  clockOffsetMs: number
}

export interface OrderReceipt {
  channel: string
  orderId: number
  message: string
}

export interface RunResult {
  success: boolean
  state: string
  message: string
  order?: OrderReceipt
  orderId: number
  paymentFile?: string
  elapsedSeconds: number
  attempts: number
  uncertain: boolean
  ticketTypeId: number
  ticketName: string
}

export interface TaskStatus {
  ticketTypeId: number
  ticketName: string
  state: string
  metrics: TaskMetrics
  result?: RunResult
}

export interface RunnerSnapshot {
  state: string
  logs: string
  logLen: number
  result?: RunResult
  results: RunResult[]
  tasks: TaskStatus[]
}

export interface AppLimits {
  defaultIntervalMs: number
  minIntervalMs: number
  maxIntervalMs: number
  defaultDurationMinutes: number
  maxDurationMinutes: number
  defaultWarmupSeconds: number
  maxWarmupSeconds: number
  defaultAdvanceMs: number
  maxAdvanceMs: number
}

export interface BootstrapResponse {
  ok: boolean
  appName: string
  version: string
  dataDir: string
  loginUrl: string
  userTicketsUrl: string
  limits: AppLimits
  account: AccountStatusView
  notifications: NotificationState
  settings: Record<string, unknown>
  run: RunnerSnapshot
}
