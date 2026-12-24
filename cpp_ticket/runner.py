"""Ticket-grabbing orchestration for AllCPP.

The runner separates safe retries from requests that may have created an
order.  When a purchase request has an uncertain outcome (for example a read
timeout after the request was sent), it stops and asks the user to inspect the
order list instead of resubmitting, which avoids accidental duplicate orders.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import qrcode

from .client import CppClient
from .constants import (
    TERMINAL_MESSAGE_HINTS,
)
from .exceptions import (
    CppApiError,
    CppAuthError,
    CppChallengeError,
    CppError,
    CppLimitError,
    CppNetworkError,
    CppNotStartedError,
    CppProtocolError,
    CppRateLimitError,
    CppSoldOutError,
)
from .models import (
    OrderReceipt,
    RunConfig,
    RunResult,
    TicketType,
    format_time_ms,
    parse_time_ms,
)
from .notify import TicketNotifier
from .store import CredentialStore, write_private_json

CN_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
MAX_LOG_LINES = 800
LOG_THROTTLE_SECONDS = 2.0


def now_text() -> str:
    return datetime.now(CN_TZ).strftime("%H:%M:%S.%f")[:-3]


def parse_start_time(value: str | None) -> float | None:
    """Parse a Beijing-time datetime (optionally with milliseconds) into epoch ms."""

    text = str(value or "").strip()
    if not text:
        return None
    parsed = parse_time_ms(text)
    if parsed is None:
        raise ValueError(
            "开售时间格式不正确，请使用 2026-12-24 20:00:00.000 或 2026-12-24 20:00:00"
        )
    return float(parsed)


def _format_epoch_ms(value: float | int | None) -> str:
    if not value:
        return ""
    return format_time_ms(round(float(value)), include_ms=True)


def _terminal_error(message: str) -> bool:
    return any(hint in message for hint in TERMINAL_MESSAGE_HINTS)


@dataclass(slots=True)
class TaskStatus:
    ticket_type_id: int
    ticket_name: str
    state: str
    result: RunResult | None = None


@dataclass(slots=True)
class RunnerSnapshot:
    state: str
    logs: str
    result: RunResult | None
    results: tuple[RunResult, ...] = ()
    tasks: tuple[TaskStatus, ...] = ()


class TicketRunner:
    def __init__(
        self,
        config: RunConfig,
        client: CppClient,
        store: CredentialStore,
        *,
        log: Callable[[str], None],
        stop_event: threading.Event,
        notifier: TicketNotifier | None = None,
    ) -> None:
        self.config = config.normalized()
        self.client = client
        self.store = store
        self._log = log
        self._stop = stop_event
        self._attempts = 0
        self._last_error = ""
        self._last_error_log = 0.0
        self._rate_limit_streak = 0
        self._notifier = notifier
        self._poll_waiting = False
        self._ticket_name = self.config.ticket_name or str(self.config.ticket_type_id)

    # ------------------------------------------------------------------
    def run(self) -> RunResult:
        started = time.monotonic()
        try:
            return self._run(started)
        except CppChallengeError as exc:
            detail = str(exc)
            if "答题" in detail:
                instruction = (
                    "请到 cp.allcpp.cn 或 CPP App 完成答题，账号转为正式用户后"
                    "再重新开始。本工具不会代答。"
                )
            else:
                instruction = (
                    "请到 cp.allcpp.cn 或 CPP App 手动完成人机校验，"
                    "然后重新登录或导入最新 Cookie 后再试。本工具不会绕过验证码。"
                )
            return self._finish(
                False,
                "blocked",
                f"{detail}。{instruction}",
                started,
            )
        except CppAuthError as exc:
            return self._finish(False, "failed", str(exc), started)
        except CppLimitError as exc:
            return self._finish(False, "failed", str(exc), started)
        except CppNetworkError as exc:
            if exc.uncertain:
                return self._finish(
                    False,
                    "uncertain",
                    f"{exc}。下单请求结果不确定，为避免重复下单已停止；"
                    "请立即到「我的票单 → 待付款」核实。",
                    started,
                    uncertain=True,
                )
            return self._finish(False, "failed", str(exc), started)
        except CppProtocolError as exc:
            if exc.uncertain:
                return self._finish(
                    False,
                    "uncertain",
                    f"{exc}。下单响应无法确认，为避免重复下单已停止；"
                    "请立即到「我的票单 → 待付款」核实。",
                    started,
                    uncertain=True,
                )
            return self._finish(False, "failed", str(exc), started)
        except CppError as exc:
            return self._finish(False, "failed", str(exc), started)
        except Exception as exc:  # pragma: no cover - last-resort UI safety
            self._log(f"未预期错误：{type(exc).__name__}: {exc}")
            return self._finish(False, "failed", f"运行失败：{exc}", started)

    # ------------------------------------------------------------------
    def _finish(
        self,
        success: bool,
        state: str,
        message: str,
        started: float,
        *,
        order: OrderReceipt | None = None,
        qr_path: str = "",
        pay_url: str = "",
        pay_html_path: str = "",
        payment_file: str = "",
        uncertain: bool = False,
    ) -> RunResult:
        result = RunResult(
            success=success,
            state=state,
            message=message,
            order=order,
            qr_path=qr_path,
            pay_url=pay_url,
            pay_html_path=pay_html_path,
            payment_file=payment_file,
            elapsed_seconds=time.monotonic() - started,
            attempts=self._attempts,
            uncertain=uncertain,
            ticket_type_id=self.config.ticket_type_id,
            ticket_name=self._ticket_name,
        )
        if self._notifier is not None:
            try:
                self._notifier.notify_state(result.state)
            except Exception as exc:  # notifications must never affect the order
                self._log(f"通知发送异常（{type(exc).__name__}），不影响下单结果")
        return result

    def _run(self, started: float) -> RunResult:
        config = self.config
        if not self.client.credentials.is_logged_in:
            raise CppAuthError("请先在「账号登录」中登录 AllCPP 账号")
        if not config.event_id or not config.ticket_type_id:
            raise CppApiError("请先加载活动并选择票档")
        if not config.count:
            raise CppApiError("购票数量无效")

        self._log("正在验证登录状态")
        self.client.sync_user()
        if self.client.credentials.account_status == 2:
            raise CppChallengeError("该账号尚未完成答题，无法购票")
        account = self.client.credentials.safe_summary()
        self._log(account)

        self._log(f"加载活动 {config.event_id} 的票档")
        while True:
            try:
                ticket_data = self.client.get_ticket_data(config.event_id)
                self._reset_backoff()
                break
            except CppRateLimitError as exc:
                self._note_error(f"加载票档被限流：{exc}")
                self._backoff()
            except CppNetworkError as exc:
                self._note_error(f"加载票档网络异常：{exc}")
                self._sleep_interval()
            if self._stop.is_set():
                return self._finish(False, "stopped", "已停止", started)
        ticket = ticket_data.find(config.ticket_type_id)
        if ticket is None:
            raise CppApiError("所选票档已不存在，请重新加载票档")
        event_name = config.event_name or ticket_data.event.name or ticket_data.name
        ticket_name = ticket.name
        if ticket_name:
            self._ticket_name = ticket_name
        self._log(
            f"活动：{event_name or config.event_id}；票档：{ticket_name}；"
            f"单价 ¥{ticket.price_yuan}；数量 {config.count}"
        )

        if ticket.purchase_num and (ticket.purchase_num - ticket.lock_num) < config.count:
            raise CppLimitError(
                f"该票档每人限购 {ticket.purchase_num} 张，"
                f"当前已锁定/购买 {ticket.lock_num} 张，无法再买 {config.count} 张"
            )
        if ticket.realname_auth and len(config.purchaser_ids) != config.count:
            raise CppApiError(f"该票档需要实名观演人，请选择恰好 {config.count} 位购票人")
        if len(config.purchaser_ids) > config.count:
            raise CppApiError("选择的购票人数量多于购票数量")

        target_ms = self._resolve_start_ms(config, ticket)
        if target_ms and target_ms > (time.time() * 1000 + 5000):
            sync = getattr(self.client, "sync_time", None)
            if callable(sync):
                try:
                    source = sync()
                    self._log(
                        f"时间校准：{source}"
                        + (
                            f"（服务器时间偏差 {self.client.server_offset:+.3f}s）"
                            if source == "ntp"
                            else "（NTP 不可用，使用系统/HTTP 时间兜底）"
                        )
                    )
                except CppError as exc:
                    self._log(f"时间校准失败，继续使用本机时间：{exc}")
        self._log(
            "计划开售时间："
            + (_format_epoch_ms(target_ms) if target_ms else "立即开始（未设置开售时间）")
        )
        if target_ms:
            if config.submit_at_start and config.warmup_seconds > 0:
                target_ms, stopped = self._prestart_refresh(target_ms)
                if stopped:
                    return self._finish(False, "stopped", "已停止", started)
            stopped = self._wait_until(target_ms)
            if stopped:
                return self._finish(False, "stopped", "已停止", started)
            self._log("开售时间已到，进入开售检测/提交阶段")

        deadline = time.monotonic() + max(1, config.duration_minutes) * 60
        self._log(
            f"开始抢票：重试间隔 {config.interval_ms}ms，最长运行 {config.duration_minutes} 分钟"
        )

        while True:
            if self._stop.is_set():
                return self._finish(False, "stopped", "已停止", started)
            if time.monotonic() >= deadline:
                return self._finish(
                    False,
                    "failed",
                    self._last_error or "达到最长运行时间，仍未抢到票",
                    started,
                )

            if not config.submit_at_start:
                try:
                    ticket_data = self.client.get_ticket_data(config.event_id)
                    self._reset_backoff()
                except CppRateLimitError as exc:
                    self._note_error(f"余票查询被限流：{exc}（已退避）")
                    self._backoff()
                    continue
                except CppAuthError:
                    raise
                except CppNetworkError as exc:
                    self._note_error(f"余票查询网络异常：{exc}")
                    self._sleep_interval()
                    continue
                current = ticket_data.find(config.ticket_type_id)
                if current is None:
                    return self._finish(False, "failed", "所选票档已不存在", started)
                ticket = current
                if not ticket.is_on_sale(int(self.client.now() * 1000)):
                    self._note_error("开售检测：接口尚未开售，等待中")
                    self._poll_waiting = True
                    self._sleep_interval()
                    continue
                if ticket.remainder < config.count:
                    self._note_error(
                        f"开售检测：已进入售票时段，当前余票 {ticket.remainder}，等待放票"
                    )
                    self._poll_waiting = True
                    self._sleep_interval()
                    continue
                if self._poll_waiting:
                    self._log("开售检测：检测到已开售且余票充足，提交订单")
                    self._poll_waiting = False

            try:
                receipt = self._attempt(ticket)
            except CppNotStartedError as exc:
                self._reset_backoff()
                self._note_error(f"开售检测：{str(exc) or '开票时间未到'}，继续检测")
                self._sleep_interval()
                continue
            except CppSoldOutError as exc:
                self._reset_backoff()
                self._note_error(f"开售检测：{str(exc) or '当前无票'}，继续重试")
                self._sleep_interval()
                continue
            except CppRateLimitError as exc:
                self._note_error(f"{exc}（已退避）")
                self._backoff()
                continue
            except CppChallengeError:
                raise
            except CppAuthError:
                raise
            except CppLimitError:
                raise
            except CppProtocolError as exc:
                if exc.uncertain:
                    raise
                self._reset_backoff()
                self._note_error(str(exc))
                self._sleep_interval()
                continue
            except CppNetworkError as exc:
                if exc.uncertain:
                    raise
                self._note_error(str(exc))
                self._sleep_interval()
                continue
            except CppApiError as exc:
                message = str(exc)
                if "答题" in message or "请先完成" in message:
                    raise CppChallengeError(message) from exc
                if _terminal_error(message):
                    raise
                self._reset_backoff()
                self._note_error(message)
                self._sleep_interval()
                continue
            except CppError as exc:
                self._note_error(str(exc))
                self._sleep_interval()
                continue

            qr_path, pay_html_path, payment_file = self._prepare_payment(receipt)
            is_native_app = bool(receipt.pay_payload) or (
                getattr(self.client, "protocol", "web") == "app"
            )
            if is_native_app:
                self._log("原生 App 下单成功，官方接口已返回明确成功响应")
                self._log(
                    "请立刻打开手机官方 CPP App →「我的票单」→「待付款」完成支付；"
                    "本工具不会自动付款"
                )
                if not payment_file:
                    self._log("本地支付信息文件未生成，但订单可能已创建；请直接以官方 App 为准")
            elif receipt.channel == "wechat" and (receipt.order_code or receipt.pay_url):
                self._log("下单成功，已生成微信支付二维码")
            elif receipt.channel == "alipay" and (receipt.pay_html or receipt.pay_url):
                self._log("下单成功，已生成支付宝付款页面")
            else:
                self._log("下单成功")
            if receipt.order_id:
                self._log(f"订单号：{receipt.order_id}，请在订单关闭前完成支付")
                if getattr(self.client, "protocol", "web") != "app":
                    self._verify_order(receipt.order_id)
            elif is_native_app:
                self._log("接口未返回数字订单号，请直接用官方 CPP App 的「待付款」核对并支付")
            return self._finish(
                True,
                "success",
                "下单成功，请尽快完成支付",
                started,
                order=receipt,
                qr_path=qr_path,
                pay_url=receipt.pay_url,
                pay_html_path=pay_html_path,
                payment_file=payment_file,
            )

    # ------------------------------------------------------------------
    def _prestart_refresh(self, target_ms: float) -> tuple[float, bool]:
        """Re-check the ticket catalogue just before a scheduled opening.

        This is the AllCPP native-API counterpart of biliTickerBuy's pre-start
        warmup/page gate.  It never sends an order request.  If the official
        ticket list moves the opening later, the countdown is adjusted.  A
        manual start time (for example a second-wave sale) is never shortened
        back to an older API timestamp.
        """

        config = self.config
        warmup_ms = max(0, int(config.warmup_seconds)) * 1000
        if warmup_ms <= 0:
            return target_ms, False
        manual_start = bool(config.start_time)
        while True:
            if self._stop.is_set():
                return target_ms, True
            remaining = target_ms - self.client.now() * 1000
            if remaining <= 0:
                return target_ms, False
            if remaining > warmup_ms + 500:
                if self._wait_until(target_ms - warmup_ms):
                    return target_ms, True
            self._log(
                f"开售复检：距计划时间 {max(0.0, (target_ms - self.client.now() * 1000) / 1000):.0f} 秒，"
                "刷新最新票档与开售时间"
            )
            try:
                ticket_data = self.client.get_ticket_data(config.event_id)
                self._reset_backoff()
            except CppRateLimitError as exc:
                self._note_error(f"开售复检被限流：{exc}，保留原计划时间继续等待")
                return target_ms, False
            except CppNetworkError as exc:
                self._note_error(f"开售复检网络异常：{exc}，保留原计划时间继续等待")
                return target_ms, False
            except CppAuthError:
                raise
            except CppError as exc:
                self._note_error(f"开售复检失败：{exc}，保留原计划时间继续等待")
                return target_ms, False
            current = ticket_data.find(config.ticket_type_id)
            if current is None:
                self._note_error("开售复检未找到所选票档，保留原计划时间继续等待")
                return target_ms, False
            refreshed = float(current.sell_start_ms) if current.sell_start_ms else None
            if refreshed is not None and refreshed > target_ms + 1000:
                self._log(
                    f"开售复检：官方票档开售时间调整为 {_format_epoch_ms(refreshed)}，继续等待"
                )
                target_ms = refreshed
                continue
            if manual_start and refreshed is not None and refreshed < target_ms - 1000:
                self._log(
                    "开售复检：接口仍显示较早的上一波开售时间，保留手动计划时间 "
                    f"{_format_epoch_ms(target_ms)}"
                )
                return target_ms, False
            if refreshed is not None and refreshed < target_ms - 1000:
                self._log(
                    f"开售复检：官方开售时间提前到 {_format_epoch_ms(refreshed)}，按新时间执行"
                )
                target_ms = refreshed
                continue
            self._log("开售复检：票档仍存在，开售时间未变")
            return target_ms, False

    def _resolve_start_ms(self, config: RunConfig, ticket: TicketType) -> float | None:
        if config.start_time:
            return parse_start_time(config.start_time)
        return float(ticket.sell_start_ms) if ticket.sell_start_ms else None

    def _wait_until(self, target_ms: float) -> bool:
        last_log = 0.0
        while True:
            if self._stop.is_set():
                return True
            remaining = target_ms - self.client.now() * 1000
            if remaining <= 0:
                break
            if remaining > 1000:
                if time.monotonic() - last_log >= 10:
                    self._log(f"距开售还有 {remaining / 1000:.1f} 秒")
                    last_log = time.monotonic()
                wait = min(1.0, (remaining - 200) / 1000)
            elif remaining > 50:
                wait = min(0.05, (remaining - 20) / 1000)
            elif remaining > 5:
                wait = max(0.001, (remaining - 2) / 1000)
            else:
                # Sub-5ms busy wait avoids OS timer overshoot right at launch.
                continue
            if self._stop.wait(wait):
                return True
        return False

    def _attempt(self, ticket: TicketType) -> OrderReceipt:
        self._attempts += 1
        if self._attempts <= 3 or self._attempts % 10 == 0:
            self._log(
                f"第 {self._attempts} 次提交订单"
                + (f"（当前余票 {ticket.remainder}）" if ticket.remainder >= 0 else "")
            )
        return self.client.purchase(
            ticket,
            event_id=self.config.event_id,
            count=self.config.count,
            purchaser_ids=self.config.purchaser_ids,
            channel=self.config.payment_channel,
        )

    def _sleep_interval(self) -> None:
        self._stop.wait(self.config.interval_ms / 1000)

    def _backoff(self) -> None:
        self._rate_limit_streak += 1
        delay = min(30.0, 2.0 * (2 ** (self._rate_limit_streak - 1)))
        self._log(f"触发限流/拥堵，退避 {delay:.0f} 秒后重试")
        self._stop.wait(delay)

    def _reset_backoff(self) -> None:
        self._rate_limit_streak = 0

    def _note_error(self, message: str) -> None:
        now = time.monotonic()
        if message != self._last_error or now - self._last_error_log >= LOG_THROTTLE_SECONDS:
            self._log(f"下单未成功：{message}")
            self._last_error = message
            self._last_error_log = now

    def _prepare_payment(self, receipt: OrderReceipt) -> tuple[str, str, str]:
        qr_path = ""
        pay_html_path = ""
        payment_file = ""
        try:
            self.store.pay_dir.mkdir(parents=True, exist_ok=True)
            qr_payload = receipt.order_code or (
                receipt.pay_url if receipt.channel == "wechat" else ""
            )
            if qr_payload:
                target = self.store.pay_dir / f"wechat_{receipt.order_id or int(time.time())}.png"
                qrcode.make(qr_payload).save(target)
                qr_path = str(target)
            if receipt.pay_html:
                target = self.store.pay_dir / f"alipay_{receipt.order_id or int(time.time())}.html"
                target.write_text(receipt.pay_html, encoding="utf-8")
                pay_html_path = str(target)
            if receipt.pay_payload or getattr(self.client, "protocol", "web") == "app":
                if receipt.order_id:
                    filename = f"app_order_{receipt.order_id}.json"
                else:
                    filename = (
                        f"app_order_{self.config.ticket_type_id}_{int(time.time() * 1000)}.json"
                    )
                target = self.store.pay_dir / filename
                payload = {
                    "created_at": datetime.now(CN_TZ).isoformat(timespec="seconds"),
                    "protocol": "app-ios",
                    "channel": receipt.channel,
                    "order_id": receipt.order_id,
                    "order_info": receipt.pay_payload,
                    "message": receipt.message,
                    "raw": receipt.raw,
                }
                write_private_json(target, payload)
                payment_file = str(target)
        except OSError as exc:
            self._log(f"生成本地支付文件失败，但订单已创建：{exc}")
        except Exception as exc:  # qrcode/Pillow errors
            self._log(f"生成支付二维码失败，但订单已创建：{exc}")
        return qr_path, pay_html_path, payment_file

    def _verify_order(self, order_id: int) -> None:
        try:
            found = self.client.sync_order_presence(order_id)
        except CppError as exc:
            self._log(f"订单已返回，但待付款列表暂时查询失败：{exc}")
            return
        if found:
            self._log("订单已出现在「待付款」列表中")
        else:
            self._log("订单号已返回，但列表中暂未查到；可能还未刷新，请稍后手动核实")


class RunManager:
    """Thread-safe bridge between one or more ticket runners and the Gradio UI."""

    def __init__(
        self,
        store: CredentialStore,
        *,
        notifier_factory: Callable[[Callable[[str], None]], TicketNotifier | None] | None = None,
    ) -> None:
        self.store = store
        self._notifier_factory = notifier_factory
        self._lock = threading.Lock()
        self._state = "idle"
        self._logs: deque[str] = deque(maxlen=MAX_LOG_LINES)
        self._result: RunResult | None = None
        self._results: list[RunResult] = []
        self._tasks: list[TaskStatus] = []
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    def log(self, message: str) -> None:
        line = f"[{now_text()}] {message}"
        with self._lock:
            self._logs.append(line)

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def snapshot(self) -> RunnerSnapshot:
        with self._lock:
            tasks = tuple(
                TaskStatus(
                    ticket_type_id=task.ticket_type_id,
                    ticket_name=task.ticket_name,
                    state=task.state,
                    result=task.result,
                )
                for task in self._tasks
            )
            results = tuple(task.result for task in self._tasks if task.result is not None)
            return RunnerSnapshot(
                state=self._state,
                logs="\n".join(self._logs),
                result=self._result,
                results=results,
                tasks=tasks,
            )

    def start(self, config: RunConfig, client: CppClient) -> None:
        self.start_many([config], lambda: client)

    def start_many(
        self,
        configs: list[RunConfig],
        client_factory: Callable[[], CppClient],
    ) -> None:
        normalized = [cfg.normalized() for cfg in configs]
        if not normalized:
            raise ValueError("至少需要选择一个票档")
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise RuntimeError("当前已有抢票任务在运行")
            self._state = "running"
            self._logs.clear()
            self._result = None
            self._results = []
            self._tasks = [
                TaskStatus(
                    ticket_type_id=cfg.ticket_type_id,
                    ticket_name=cfg.ticket_name or str(cfg.ticket_type_id),
                    state="running",
                )
                for cfg in normalized
            ]
            self._stop_event = threading.Event()
            self._thread = threading.Thread(
                target=self._run_batch,
                args=(normalized, client_factory),
                name="cpp-ticket-runner",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> bool:
        with self._lock:
            running = self._thread is not None and self._thread.is_alive()
            if not running:
                return False
            self._stop_event.set()
        self.log("收到停止请求；若下单请求已发出，将等待该请求返回")
        return True

    def _run_one(
        self,
        index: int,
        config: RunConfig,
        client_factory: Callable[[], CppClient],
        *,
        prefixed: bool,
    ) -> RunResult:
        label = config.ticket_name or str(config.ticket_type_id)
        log_fn = (lambda msg: self.log(f"[{label}] {msg}")) if prefixed else self.log
        notifier = None
        if self._notifier_factory:
            try:
                notifier = self._notifier_factory(log_fn)
            except Exception as exc:
                log_fn(f"通知初始化失败（{type(exc).__name__}），继续运行且不影响下单")
        client = client_factory()
        runner = TicketRunner(
            config,
            client,
            self.store,
            log=log_fn,
            stop_event=self._stop_event,
            notifier=notifier,
        )
        try:
            result = runner.run()
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()
        state = result.state or ("success" if result.success else "failed")
        with self._lock:
            if index < len(self._tasks):
                self._tasks[index].ticket_name = result.ticket_name or label
                self._tasks[index].state = state
                self._tasks[index].result = result
        if state == "blocked":
            self._stop_event.set()
        if prefixed:
            if result.success:
                log_fn("下单成功，请尽快支付")
            elif state == "stopped":
                log_fn("已停止")
            else:
                log_fn(f"结束：{result.message}")
        return result

    def _run_batch(
        self,
        configs: list[RunConfig],
        client_factory: Callable[[], CppClient],
    ) -> None:
        if len(configs) == 1:
            results = [self._run_one(0, configs[0], client_factory, prefixed=False)]
        else:
            names = "、".join(cfg.ticket_name or str(cfg.ticket_type_id) for cfg in configs)
            self.log(f"同时启动 {len(configs)} 个票档并发抢票：{names}")
            results_map: dict[int, RunResult] = {}

            def worker(idx: int, cfg: RunConfig) -> None:
                results_map[idx] = self._run_one(idx, cfg, client_factory, prefixed=True)

            threads = [
                threading.Thread(
                    target=worker,
                    args=(idx, cfg),
                    name=f"cpp-ticket-worker-{cfg.ticket_type_id}",
                    daemon=True,
                )
                for idx, cfg in enumerate(configs)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            results = [results_map[idx] for idx in range(len(configs)) if idx in results_map]

        aggregate, agg_state = self._summarize_results(results)
        with self._lock:
            self._results = list(results)
            self._result = aggregate
            self._state = agg_state
        if aggregate.success:
            self.log(f"流程结束：{aggregate.message}")
        elif agg_state == "stopped":
            self.log("流程结束：已停止")
        else:
            self.log(f"流程结束：{aggregate.message}")

    @staticmethod
    def _summarize_results(results: list[RunResult]) -> tuple[RunResult, str]:
        if len(results) == 1:
            only = results[0]
            state = only.state or ("success" if only.success else "failed")
            return only, state

        succeeded = [r for r in results if r.success]
        uncertain = [r for r in results if r.state == "uncertain"]
        blocked = [r for r in results if r.state == "blocked"]
        stopped = [r for r in results if r.state == "stopped"]
        total = len(results)

        if len(succeeded) == total:
            state = "success"
            message = f"全部 {total} 个票档下单成功，请尽快在官方 App 完成支付"
        elif succeeded:
            state = "success"
            names = "、".join(r.ticket_name or str(r.ticket_type_id) for r in succeeded)
            other = total - len(succeeded)
            message = (
                f"已成功 {len(succeeded)}/{total} 个票档（{names}）；另有 {other} 个未成功，请核对"
            )
        elif uncertain:
            state = "uncertain"
            message = "有票档下单结果不确定，请立即到官方 App「待付款」核实，勿重复提交"
        elif blocked:
            state = "blocked"
            message = blocked[0].message
        elif len(stopped) == total:
            state = "stopped"
            message = "已停止"
        else:
            state = "failed"
            message = "全部票档均未抢到，请查看日志"

        aggregate = RunResult(
            success=bool(succeeded),
            state=state,
            message=message,
            order=succeeded[0].order if succeeded else None,
            attempts=sum(r.attempts for r in results),
            elapsed_seconds=max((r.elapsed_seconds for r in results), default=0.0),
            uncertain=bool(uncertain),
        )
        return aggregate, state


__all__ = [
    "CN_TZ",
    "RunManager",
    "RunnerSnapshot",
    "TaskStatus",
    "TicketRunner",
    "now_text",
    "parse_start_time",
]
