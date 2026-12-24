<script setup lang="ts">
defineProps<{
  dataDir: string
  defaultWarmupSeconds: number
}>()
</script>

<template>
  <section class="cpp-panel cpp-guide">
    <h2>快速使用（Go + Vue 单文件版）</h2>
    <ol>
      <li>
        <strong>首页登录与通知</strong>：在首页「账号与通知」输入大陆手机号 → 点击「发送验证码」→
        填入 6 位验证码 → 点击「原生 App 登录」（也可展开「备用方式」粘贴浏览器 Cookie）。同页可直接配置本机通知与
        <strong>ntfy / Bark / Server酱 / PushPlus / Telegram</strong> 远程推送并发送测试通知。
      </li>
      <li>
        <strong>选择场次、多选票档并拖入购票人</strong>：切换到第二个标签页「抢票工作台」，粘贴活动 ID（如
        <code>7454</code>）或活动链接并加载；点击选择<strong>一个或多个票档</strong>（每多选一个票档，下方即新增一个独立票档框），直接将上方常用购票人<strong>拖入对应票档右侧框中</strong>（拖入顺序即提交顺序，也可点击「同步到其他票档」一键复用）。
      </li>
      <li>
        <strong>核对并启动</strong>：确认右侧「待下单核对」卡片中的总价、各票档数量与实名人数无误，设置开售时间（北京时间
        UTC+8，<strong>精确到毫秒</strong>，如 <code>2026-12-24 20:00:00.000</code>）、固定重试间隔（默认
        300ms）与可选提前发射毫秒数，提前点击「开始抢票」。
      </li>
      <li>
        <strong>手动付款</strong>：任一票档下单成功后会自动停止该票档并立即推送通知（其他天数票档继续并发抢票），<strong>请立刻打开手机官方
        CPP App →「我的票单」→「待付款」完成支付</strong>。
      </li>
    </ol>

    <h2>针对实战日志的成功率优化</h2>
    <ul>
      <li>
        <strong>通道拥挤不退避</strong>：开售前 5 分钟网关高频返回「通道拥挤，请稍后再试」时，不再触发
        2s→4s→8s→30s 指数退避，而是严格按你设置的固定间隔持续发起请求。
      </li>
      <li>
        <strong>开售前 T-15s 多样本 NTP 重校准</strong>：避免提前 1 小时挂机导致的本地时钟漂移，结合最后 3ms
        无抖动自旋等待，把发射误差控制在毫秒级以内。
      </li>
      <li>
        <strong>T-10s 复检与 TLS 长连接预热</strong>：开售前默认提前 {{ defaultWarmupSeconds }} 秒刷新官方票档并保持
        HTTP Keep-Alive 长连接，首枪免去冷 TLS 握手延迟；同时支持设置「提前发射 (ms)」补偿网络单程延迟。
      </li>
      <li>
        <strong>精准网络错误区分</strong>：通过 Go <code>httptrace</code> 区分建连失败（请求未发出，安全重试）与已发包后的读超时/5xx（结果不确定，立即停止防重复下单）。
      </li>
    </ul>

    <h2>注意事项</h2>
    <ul>
      <li>本工具为非官方辅助工具，仅供个人学习与自用，请遵守 AllCPP 与主办方规则。</li>
      <li>
        <strong>不绕过验证、不代付款</strong>：遇到人机校验或答题会立即停止；遇到 5xx / 读超时 /
        结果不确定时会立即停止以防重复下单，请先去官方 App「待付款」核实。
      </li>
      <li>
        登录态、通知配置与支付交接文件仅保存在本机：<code>{{ dataDir || '~/.cpp-ticket' }}</code>（权限
        <code>0600</code>），请勿分享给他人。
      </li>
    </ul>
  </section>
</template>
