<script setup lang="ts">
import { reactive, ref, watch } from 'vue'
import { api } from '../api/client'
import type { AccountStatusView, NotificationConfig, NotificationState } from '../types'

const props = defineProps<{
  account: AccountStatusView
  notifications: NotificationState
  loginUrl: string
}>()

const emit = defineEmits<{
  (e: 'account-updated', account: AccountStatusView): void
  (e: 'notifications-updated', state: NotificationState): void
}>()

const smsPhone = ref('')
const smsCode = ref('')
const cookieText = ref('')
const authBusy = ref(false)
const authFeedback = ref<{ type: 'ok' | 'err' | 'warn'; text: string } | null>(null)

const notifyBusy = ref(false)
const notifyFeedback = ref<{ type: 'ok' | 'err' | 'warn'; text: string } | null>(null)

const eventOptions = [
  { label: '下单成功', value: 'success' },
  { label: '结果不确定', value: 'uncertain' },
  { label: '需人工处理（校验/答题）', value: 'blocked' },
  { label: '运行失败/超时', value: 'failed' },
  { label: '手动停止', value: 'stopped' },
]

const form = reactive<NotificationConfig>({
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
})

watch(
  () => props.notifications.config,
  (cfg) => {
    if (!cfg) return
    form.local_enabled = Boolean(cfg.local_enabled)
    form.sound = Boolean(cfg.sound)
    form.events = Array.isArray(cfg.events) ? [...cfg.events] : []
    form.bark_token = cfg.bark_token || ''
    form.serverchan_key = cfg.serverchan_key || ''
    form.pushplus_token = cfg.pushplus_token || ''
    form.ntfy_url = cfg.ntfy_url || ''
    form.ntfy_username = cfg.ntfy_username || ''
    form.ntfy_password = cfg.ntfy_password || ''
    form.telegram_bot_token = cfg.telegram_bot_token || ''
    form.telegram_chat_id = cfg.telegram_chat_id || ''
    form.telegram_http_proxy = cfg.telegram_http_proxy || ''
  },
  { immediate: true, deep: true }
)

function toggleEvent(val: string) {
  const idx = form.events.indexOf(val)
  if (idx >= 0) {
    form.events.splice(idx, 1)
  } else {
    form.events.push(val)
  }
}

async function onSendSMS() {
  authFeedback.value = null
  authBusy.value = true
  try {
    const res = await api.sendSMS(smsPhone.value)
    authFeedback.value = { type: 'ok', text: res.message }
  } catch (err) {
    authFeedback.value = { type: 'err', text: (err as Error).message }
  } finally {
    authBusy.value = false
  }
}

async function onLoginSMS() {
  authFeedback.value = null
  authBusy.value = true
  try {
    const res = await api.loginSMS(smsPhone.value, smsCode.value)
    smsCode.value = ''
    emit('account-updated', res.account)
    authFeedback.value = { type: 'ok', text: res.message }
  } catch (err) {
    authFeedback.value = { type: 'err', text: (err as Error).message }
  } finally {
    authBusy.value = false
  }
}

async function onImportCookie() {
  authFeedback.value = null
  authBusy.value = true
  try {
    const res = await api.importCookie(cookieText.value)
    cookieText.value = ''
    emit('account-updated', res.account)
    authFeedback.value = { type: 'ok', text: res.message }
  } catch (err) {
    authFeedback.value = { type: 'err', text: (err as Error).message }
  } finally {
    authBusy.value = false
  }
}

async function onVerifyAccount() {
  authFeedback.value = null
  authBusy.value = true
  try {
    const res = await api.verifyAccount()
    emit('account-updated', res.account)
    authFeedback.value = { type: 'ok', text: res.message }
  } catch (err) {
    authFeedback.value = { type: 'err', text: (err as Error).message }
  } finally {
    authBusy.value = false
  }
}

async function onLogout() {
  authFeedback.value = null
  authBusy.value = true
  try {
    const res = await api.logout()
    emit('account-updated', res.account)
    authFeedback.value = { type: 'warn', text: res.message }
  } catch (err) {
    authFeedback.value = { type: 'err', text: (err as Error).message }
  } finally {
    authBusy.value = false
  }
}

async function onSaveNotifications() {
  notifyFeedback.value = null
  notifyBusy.value = true
  try {
    const res = await api.saveNotifications({ ...form, events: [...form.events] })
    emit('notifications-updated', {
      config: res.config,
      summary: res.summary,
      remotes: res.remotes,
      issues: res.issues,
    })
    notifyFeedback.value = { type: 'ok', text: res.message }
  } catch (err) {
    notifyFeedback.value = { type: 'err', text: (err as Error).message }
  } finally {
    notifyBusy.value = false
  }
}

async function onTestNotifications() {
  notifyFeedback.value = null
  notifyBusy.value = true
  try {
    const res = await api.testNotifications({ ...form, events: [...form.events] })
    emit('notifications-updated', {
      config: res.config,
      summary: res.summary,
      remotes: res.remotes,
      issues: res.issues,
    })
    notifyFeedback.value = { type: res.ok ? 'ok' : 'warn', text: res.message }
  } catch (err) {
    notifyFeedback.value = { type: 'err', text: (err as Error).message }
  } finally {
    notifyBusy.value = false
  }
}
</script>

<template>
  <div class="cpp-grid-account">
    <!-- Left: Account Session -->
    <section class="cpp-panel">
      <h2 class="cpp-section-title">账号会话</h2>

      <div v-if="!account.loggedIn" class="cpp-alert">
        尚未登录。推荐使用下方「原生 App 短信登录」，或展开备用方式导入浏览器 Cookie。
      </div>
      <div v-else class="cpp-alert cpp-alert--ok">
        <div>
          已登录：<strong>{{ account.nickname || 'CPP 账号' }}</strong>
          · {{ account.maskedAccount }}
          <span v-if="account.userId"> · UID {{ account.userId }}</span>
          · {{ account.verified ? '已验证' : '待验证' }}
        </div>
        <div v-if="account.needsQuiz" style="margin-top: 6px; color: #92400e">
          ⚠️ 该账号还未完成答题，购票前请先到官方 CPP App / 官网完成答题。
        </div>
      </div>

      <div class="cpp-row">
        <button type="button" class="cpp-btn" :disabled="authBusy" @click="onVerifyAccount">
          刷新校验登录态
        </button>
        <button type="button" class="cpp-btn" :disabled="authBusy" @click="onLogout">
          退出登录
        </button>
      </div>

      <div class="cpp-subtitle">原生 App 短信登录（推荐）</div>

      <div class="cpp-row">
        <div class="cpp-field">
          <label for="sms-phone">中国大陆手机号</label>
          <input
            id="sms-phone"
            v-model="smsPhone"
            class="cpp-input"
            type="tel"
            placeholder="11 位手机号"
          />
        </div>
        <button type="button" class="cpp-btn" :disabled="authBusy" @click="onSendSMS">
          发送验证码
        </button>
      </div>

      <div class="cpp-row">
        <div class="cpp-field">
          <label for="sms-code">短信验证码</label>
          <input
            id="sms-code"
            v-model="smsCode"
            class="cpp-input"
            type="text"
            placeholder="6 位验证码"
            @keyup.enter="onLoginSMS"
          />
        </div>
        <button
          type="button"
          class="cpp-btn cpp-btn--primary"
          :disabled="authBusy"
          @click="onLoginSMS"
        >
          原生 App 登录
        </button>
      </div>

      <div
        v-if="authFeedback"
        class="cpp-alert"
        :class="{
          'cpp-alert--ok': authFeedback.type === 'ok',
          'cpp-alert--warn': authFeedback.type === 'warn',
          'cpp-alert--err': authFeedback.type === 'err',
        }"
      >
        {{ authFeedback.text }}
      </div>

      <details class="cpp-accordion">
        <summary>备用方式：粘贴浏览器 Cookie</summary>
        <div class="cpp-accordion__body">
          <div class="cpp-field-hint">
            先在
            <a :href="loginUrl" target="_blank" rel="noreferrer">{{ loginUrl }}</a>
            登录，复制 <code>token</code> 与 <code>JSESSIONID</code>（支持 Cookie 字符串或 JSON）。
          </div>
          <div class="cpp-field">
            <label for="cookie-input">Cookie 字符串或 JSON</label>
            <textarea
              id="cookie-input"
              v-model="cookieText"
              class="cpp-textarea"
              placeholder="token=...; JSESSIONID=..."
            />
          </div>
          <div>
            <button type="button" class="cpp-btn" :disabled="authBusy" @click="onImportCookie">
              导入并校验 Cookie
            </button>
          </div>
        </div>
      </details>
    </section>

    <!-- Right: Notifications -->
    <section class="cpp-panel">
      <h2 class="cpp-section-title">结果通知设置</h2>

      <div class="cpp-alert">
        <div>
          当前启用渠道：<strong>{{ notifications.summary || '未配置' }}</strong>
        </div>
        <div>
          已启用远程推送：{{
            notifications.remotes?.length ? notifications.remotes.join('、') : '未配置'
          }}
        </div>
        <div class="cpp-field-hint" style="margin-top: 4px">
          配置仅写入本机私有文件（权限 0600）；通知正文不含账号、购票人或支付信息。
        </div>
        <div
          v-for="issue in notifications.issues"
          :key="issue"
          style="color: #b91c1c; margin-top: 4px"
        >
          ⚠️ {{ issue }}
        </div>
      </div>

      <div class="cpp-row cpp-row--center">
        <label class="cpp-check">
          <input v-model="form.local_enabled" type="checkbox" />
          开启本机通知
        </label>
        <label class="cpp-check">
          <input v-model="form.sound" type="checkbox" />
          播放提示音（macOS Glass）
        </label>
      </div>

      <div class="cpp-field">
        <label>触发通知的事件</label>
        <div class="cpp-check-group">
          <label v-for="opt in eventOptions" :key="opt.value" class="cpp-check">
            <input
              type="checkbox"
              :checked="form.events.includes(opt.value)"
              @change="toggleEvent(opt.value)"
            />
            {{ opt.label }}
          </label>
        </div>
      </div>

      <div class="cpp-subtitle">ntfy 远程推送</div>
      <div class="cpp-field">
        <label for="ntfy-url">ntfy Topic URL</label>
        <input
          id="ntfy-url"
          v-model="form.ntfy_url"
          class="cpp-input"
          type="url"
          placeholder="https://ntfy.sh/你的私有topic（留空则不启用）"
        />
      </div>
      <div class="cpp-row">
        <div class="cpp-field">
          <label for="ntfy-user">ntfy 用户名（可选）</label>
          <input
            id="ntfy-user"
            v-model="form.ntfy_username"
            class="cpp-input"
            type="text"
            placeholder="公开 topic 可留空"
          />
        </div>
        <div class="cpp-field">
          <label for="ntfy-pass">ntfy 密码（可选）</label>
          <input
            id="ntfy-pass"
            v-model="form.ntfy_password"
            class="cpp-input"
            type="password"
            placeholder="公开 topic 可留空"
          />
        </div>
      </div>

      <details class="cpp-accordion">
        <summary>其他远程推送（Bark / Server酱 / PushPlus / Telegram）</summary>
        <div class="cpp-accordion__body">
          <div class="cpp-field">
            <label>Bark Key 或自建地址</label>
            <input
              v-model="form.bark_token"
              class="cpp-input"
              type="password"
              placeholder="留空不启用"
            />
          </div>
          <div class="cpp-field">
            <label>Server酱 Turbo SendKey</label>
            <input
              v-model="form.serverchan_key"
              class="cpp-input"
              type="password"
              placeholder="留空不启用"
            />
          </div>
          <div class="cpp-field">
            <label>PushPlus Token</label>
            <input
              v-model="form.pushplus_token"
              class="cpp-input"
              type="password"
              placeholder="留空不启用"
            />
          </div>
          <div class="cpp-row">
            <div class="cpp-field">
              <label>Telegram Bot Token</label>
              <input
                v-model="form.telegram_bot_token"
                class="cpp-input"
                type="password"
                placeholder="留空不启用"
              />
            </div>
            <div class="cpp-field">
              <label>Telegram Chat ID</label>
              <input
                v-model="form.telegram_chat_id"
                class="cpp-input"
                type="text"
                placeholder="需与 Bot Token 同时填写"
              />
            </div>
          </div>
          <div class="cpp-field">
            <label>Telegram 代理（可选）</label>
            <input
              v-model="form.telegram_http_proxy"
              class="cpp-input"
              type="text"
              placeholder="例如 http://127.0.0.1:7890"
            />
          </div>
        </div>
      </details>

      <div class="cpp-row">
        <button
          type="button"
          class="cpp-btn cpp-btn--primary"
          :disabled="notifyBusy"
          @click="onSaveNotifications"
        >
          保存通知设置
        </button>
        <button type="button" class="cpp-btn" :disabled="notifyBusy" @click="onTestNotifications">
          保存并发送测试通知
        </button>
      </div>

      <div
        v-if="notifyFeedback"
        class="cpp-alert"
        :class="{
          'cpp-alert--ok': notifyFeedback.type === 'ok',
          'cpp-alert--warn': notifyFeedback.type === 'warn',
          'cpp-alert--err': notifyFeedback.type === 'err',
        }"
      >
        {{ notifyFeedback.text }}
      </div>
    </section>
  </div>
</template>
