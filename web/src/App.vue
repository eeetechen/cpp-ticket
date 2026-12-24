<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { api } from './api/client'
import AccountNotifyTab from './components/AccountNotifyTab.vue'
import WorkbenchTab from './components/WorkbenchTab.vue'
import GuideTab from './components/GuideTab.vue'
import type {
  AccountStatusView,
  AppLimits,
  NotificationState,
  Purchaser,
  RunnerSnapshot,
} from './types'

type TabId = 'account' | 'workbench' | 'guide'

const activeTab = ref<TabId>('account')
const appName = ref('CPP抢票助手')
const version = ref('2.0.0-go')
const dataDir = ref('')
const loginUrl = ref('https://cp.allcpp.cn/#/login/main')
const userTicketsUrl = ref('https://cp.allcpp.cn/#/user/tickets')

const limits = ref<AppLimits>({
  defaultIntervalMs: 300,
  minIntervalMs: 50,
  maxIntervalMs: 5000,
  defaultDurationMinutes: 20,
  maxDurationMinutes: 120,
  defaultWarmupSeconds: 10,
  maxWarmupSeconds: 300,
  defaultAdvanceMs: 0,
  maxAdvanceMs: 500,
})

const account = ref<AccountStatusView>({
  loggedIn: false,
  userId: 0,
  nickname: '',
  maskedAccount: '',
  accountStatus: 0,
  verified: false,
  needsQuiz: false,
})

const notifications = ref<NotificationState>({
  config: {
    local_enabled: true,
    sound: true,
    events: ['success', 'uncertain', 'blocked'],
    bark_token: '',
    serverchan_key: '',
    pushplus_token: '',
    ntfy_url: '',
    ntfy_username: '',
    ntfy_password: '',
    telegram_bot_token: '',
    telegram_chat_id: '',
    telegram_http_proxy: '',
  },
  summary: '本机通知（声音开）',
  remotes: [],
  issues: [],
})

const settings = ref<Record<string, unknown>>({})
const purchasers = ref<Purchaser[]>([])
const purchaserInfo = ref('登录后可读取常用购票人。')

const run = ref<RunnerSnapshot>({
  state: 'idle',
  logs: '',
  logLen: 0,
  results: [],
  tasks: [],
})

const bootError = ref('')
let eventSource: EventSource | null = null

async function refreshPurchasers() {
  if (!account.value.loggedIn) {
    purchasers.value = []
    purchaserInfo.value = '登录后可读取常用购票人。'
    return
  }
  try {
    const res = await api.getPurchasers()
    purchasers.value = res.purchasers || []
    purchaserInfo.value = res.info || ''
  } catch (err) {
    purchaserInfo.value = `读取购票人失败：${(err as Error).message}`
  }
}

async function onAccountUpdated(next: AccountStatusView) {
  account.value = next
  await refreshPurchasers()
}

function onNotificationsUpdated(next: NotificationState) {
  notifications.value = next
}

function onPurchasersUpdated(list: Purchaser[], info: string) {
  purchasers.value = list
  purchaserInfo.value = info
}

function onRunUpdated(snap: RunnerSnapshot) {
  run.value = snap
}

onMounted(async () => {
  try {
    const data = await api.bootstrap()
    appName.value = data.appName || appName.value
    version.value = data.version || version.value
    dataDir.value = data.dataDir || ''
    loginUrl.value = data.loginUrl || loginUrl.value
    userTicketsUrl.value = data.userTicketsUrl || userTicketsUrl.value
    if (data.limits) limits.value = data.limits
    if (data.account) account.value = data.account
    if (data.notifications) notifications.value = data.notifications
    if (data.settings) settings.value = data.settings
    if (data.run) run.value = data.run

    if (account.value.loggedIn) {
      void refreshPurchasers()
    }
  } catch (err) {
    bootError.value = `无法连接 Go 后端服务：${(err as Error).message}`
  }

  eventSource = api.openRunStream((snap) => {
    run.value = snap
  })
})

onUnmounted(() => {
  if (eventSource) {
    eventSource.close()
    eventSource = null
  }
})
</script>

<template>
  <div class="app-shell">
    <!-- Top Header -->
    <header class="cpp-header">
      <div class="cpp-header__brand">
        <img class="cpp-header__icon" src="/icon.png" alt="CPP抢票助手" />
        <div>
          <div class="cpp-header__title-row">
            <h1 class="cpp-header__title">{{ appName }}</h1>
            <span class="cpp-header__ver">v{{ version }} · Go + Vue 原生 App 协议</span>
          </div>
          <div class="cpp-header__sub">AllCPP 本地抢票工作台 · 单文件部署 · 账号与配置仅存本机</div>
        </div>
      </div>

      <div
        class="cpp-header__status"
        :class="{
          'cpp-header__status--off': !account.loggedIn,
          'cpp-header__status--warn': account.loggedIn && account.needsQuiz,
          'cpp-header__status--ok': account.loggedIn && !account.needsQuiz,
        }"
      >
        <span
          class="cpp-dot"
          :class="{
            'cpp-dot--off': !account.loggedIn,
            'cpp-dot--warn': account.loggedIn && account.needsQuiz,
            'cpp-dot--ok': account.loggedIn && !account.needsQuiz,
          }"
        />
        <span v-if="!account.loggedIn">未登录 · 请先在「账号与通知」登录</span>
        <span v-else-if="account.needsQuiz">
          {{ account.nickname || account.maskedAccount }} · 尚未完成答题
        </span>
        <span v-else> 已登录 · {{ account.nickname || account.maskedAccount }} </span>
      </div>
    </header>

    <div v-if="bootError" class="cpp-alert cpp-alert--err" style="margin-top: 12px">
      {{ bootError }}
    </div>

    <!-- Main Tabs: 1. 账号与通知 (home), 2. 抢票工作台, 3. 使用说明 -->
    <nav class="cpp-tabs" role="tablist">
      <button
        type="button"
        role="tab"
        class="cpp-tab-btn"
        :class="{ 'is-active': activeTab === 'account' }"
        :aria-selected="activeTab === 'account'"
        @click="activeTab = 'account'"
      >
        账号与通知
      </button>
      <button
        type="button"
        role="tab"
        class="cpp-tab-btn"
        :class="{ 'is-active': activeTab === 'workbench' }"
        :aria-selected="activeTab === 'workbench'"
        @click="activeTab = 'workbench'"
      >
        抢票工作台
      </button>
      <button
        type="button"
        role="tab"
        class="cpp-tab-btn"
        :class="{ 'is-active': activeTab === 'guide' }"
        :aria-selected="activeTab === 'guide'"
        @click="activeTab = 'guide'"
      >
        使用说明
      </button>
    </nav>

    <!-- Tab Panels (v-show preserves workbench form & board state across tab switches) -->
    <main>
      <AccountNotifyTab
        v-show="activeTab === 'account'"
        :account="account"
        :notifications="notifications"
        :login-url="loginUrl"
        @account-updated="onAccountUpdated"
        @notifications-updated="onNotificationsUpdated"
      />

      <WorkbenchTab
        v-show="activeTab === 'workbench'"
        :account="account"
        :limits="limits"
        :settings="settings"
        :run="run"
        :user-tickets-url="userTicketsUrl"
        :purchasers="purchasers"
        :purchaser-info="purchaserInfo"
        @purchasers-updated="onPurchasersUpdated"
        @run-updated="onRunUpdated"
      />

      <GuideTab
        v-show="activeTab === 'guide'"
        :data-dir="dataDir"
        :default-warmup-seconds="limits.defaultWarmupSeconds"
      />
    </main>

    <footer class="cpp-footer">
      CPP抢票助手 · Go + Vue 单文件原生 App 协议 · 非官方工具，仅供个人学习与自用
    </footer>
  </div>
</template>
