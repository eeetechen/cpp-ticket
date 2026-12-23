"""Ticket-grabbing orchestration.

The runner deliberately separates safe retries from requests that might have
created an order.  Once an order request has reached the server, the runner
does not blindly resubmit on network errors; it stops and asks the user to
inspect the order list, which avoids accidental duplicate orders.
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlparse

from .client import XiaomangClient
from .constants import DEFAULT_INTERVAL_MS
from .exceptions import (
    XiaomangAuthError,
    XiaomangChallengeError,
    XiaomangError,
    XiaomangNetworkError,
    XiaomangProtocolError,
    XiaomangRateLimitError,
)
from .models import Credentials, OrderDetails, TicketProduct, TicketSku
from .orders import OrderContext, build_order_payload, extract_order_context
from .store import CredentialStore

CN_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")
_MAX_QUEUE_POLL_SECONDS = 600.0
_DEFAULT_QUEUE_POLL_SECONDS = 1.0
_FALLBACK_DIRECT_CODES = {10000}
_TERMINAL_MESSAGE_WORDS = (
    "限购",
    "已购买",
    "已经购买",
    "超过购买",
    "不支持",
    "实名信息",
    "观演人",
    "身份证",
    "参数错误",
    "活动已结束",
    "不符合",
    "黑名单",
)


def now_text() -> str:
    return datetime.now(CN_TZ).strftime("%H:%M:%S")


def parse_start_time(value: str | None) -> float | None:
    """Parse a Beijing-time datetime into epoch milliseconds."""

    text = (value or "").strip()
    if not text:
        return None
    formats = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
    )
    for fmt in formats:
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        parsed = parsed.replace(tzinfo=CN_TZ)
        return parsed.timestamp() * 1000.0
    raise ValueError("开售时间格式不正确，请使用 2026-12-31 20:00:00")


@dataclass(slots=True)
class RunConfig:
    goods_id: int
    sku_id: int
    goods_num: int = 1
    viewer_ids: list[str] | None = None
    start_time: str = ""
    interval_ms: int = DEFAULT_INTERVAL_MS
    duration_minutes: int = 20
    order_mode: str = "auto"
    submit_at_start: bool = True
    auto_payment: bool = True
    contact_phone: str = ""
    contact_iso_code: str = "CN"
    seat_ids: str = ""
    order_note: str = ""

    def normalized(self) -> RunConfig:
        viewer_ids = list(dict.fromkeys(str(v) for v in (self.viewer_ids or []) if v))
        return RunConfig(
            goods_id=int(self.goods_id),
            sku_id=int(self.sku_id),
            goods_num=max(1, int(self.goods_num)),
            viewer_ids=viewer_ids,
            start_time=str(self.start_time or "").strip(),
            interval_ms=max(200, min(5000, int(self.interval_ms or DEFAULT_INTERVAL_MS))),
            duration_minutes=max(1, min(120, int(self.duration_minutes or 20))),
            order_mode=(
                self.order_mode
                if self.order_mode in {"auto", "queue", "direct"}
                else "auto"
            ),
            submit_at_start=bool(self.submit_at_start),
            auto_payment=bool(self.auto_payment),
            contact_phone=str(self.contact_phone or "").strip(),
            contact_iso_code=str(self.contact_iso_code or "CN").strip() or "CN",
            seat_ids=str(self.seat_ids or "").strip(),
            order_note=str(self.order_note or "").strip(),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "goods_id": self.goods_id,
            "sku_id": self.sku_id,
            "goods_num": self.goods_num,
            "viewer_ids": list(self.viewer_ids or []),
            "start_time": self.start_time,
            "interval_ms": self.interval_ms,
            "duration_minutes": self.duration_minutes,
            "order_mode": self.order_mode,
            "submit_at_start": self.submit_at_start,
            "auto_payment": self.auto_payment,
            "contact_phone": self.contact_phone,
            "contact_iso_code": self.contact_iso_code,
            "seat_ids": self.seat_ids,
            "order_note": self.order_note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunConfig:
        return cls(
            goods_id=int(data.get("goods_id") or 0),
            sku_id=int(data.get("sku_id") or 0),
            goods_num=int(data.get("goods_num") or 1),
            viewer_ids=list(data.get("viewer_ids") or []),
            start_time=str(data.get("start_time") or ""),
            interval_ms=int(data.get("interval_ms") or DEFAULT_INTERVAL_MS),
            duration_minutes=int(data.get("duration_minutes") or 20),
            order_mode=str(data.get("order_mode") or "auto"),
            submit_at_start=bool(data.get("submit_at_start", True)),
            auto_payment=bool(data.get("auto_payment", True)),
            contact_phone=str(data.get("contact_phone") or ""),
            contact_iso_code=str(data.get("contact_iso_code") or "CN"),
            seat_ids=str(data.get("seat_ids") or ""),
            order_note=str(data.get("order_note") or ""),
        )


@dataclass(slots=True)
class RunResult:
    success: bool
    state: str
    message: str
    order: OrderDetails | None = None
    pay_url: str = ""
    pay_channel: str = ""
    qr_path: str = ""
    elapsed_seconds: float = 0.0

    @property
    def order_detail_url(self) -> str:
        return self.order.order_detail_url if self.order else ""


class TicketRunner:
    def __init__(
        self,
        config: RunConfig,
        client: XiaomangClient,
        store: CredentialStore,
        *,
        log,
        stop_event: threading.Event,
    ) -> None:
        self.config = config.normalized()
        self.client = client
        self.store = store
        self._log = log
        self._stop = stop_event
        self._product: TicketProduct | None = None
        self._sku: TicketSku | None = None
        self._context: OrderContext | None = None

    def run(self) -> RunResult:
        started = time.time()
        self._log("开始检查登录状态和演出信息")
        if not self.client.credentials.is_logged_in:
            raise XiaomangAuthError("请先在「账号登录」中登录小芒账号")

        try:
            self.client.sync_time()
        except XiaomangError as exc:
            self._log(f"服务器时间校准失败，将使用本机时间：{exc}")

        try:
            self.client.refresh_user_config()
        except XiaomangAuthError:
            raise
        except XiaomangError as exc:
            self._log(f"读取账号配置失败（继续使用已保存版本信息）：{exc}")

        self._log(f"加载商品 {self.config.goods_id}")
        product = self.client.get_product(self.config.goods_id)
        self._product = product
        if not product.is_ticket:
            raise XiaomangError("这个商品不是演出票务商品（需要实名票务类型）")
        sku = product.find_sku(self.config.sku_id)
        if sku is None:
            raise XiaomangError("所选票档不在当前商品中，请重新加载演出")
        self._sku = sku
        self._log(f"演出：{product.goods_name}")
        self._log(f"票档：{sku.title}，单价 ¥{sku.price_yuan}，数量 {self.config.goods_num}")

        if product.realname_required and not self.config.viewer_ids:
            raise XiaomangError("该演出需要实名观演人，请先选择观演人")
        if product.realname_required:
            per_ticket = max(
                1,
                int(
                    product.ticket_info.get("idcard_buy_num")
                    or sku.idcard_buy_num
                    or 1
                ),
            )
            needs = self.config.goods_num * per_ticket
            if len(self.config.viewer_ids or []) < needs:
                raise XiaomangError(
                    f"本单预计需要 {needs} 位实名观演人，请先在「演出与票档」中勾选"
                )
        phone = (
            self.config.contact_phone
            or self.client.credentials.phone
            or ""
        ).strip()
        if not phone:
            raise XiaomangError("请填写联系人手机号")

        target_ms = self._resolve_target_ms(product)
        self._log(
            "预计开售时间："
            + (
                datetime.fromtimestamp(target_ms / 1000, CN_TZ).strftime(
                    "%Y-%m-%d %H:%M:%S"
                )
                if target_ms
                else "立即"
            )
        )

        self._save_session()

        if target_ms is not None:
            self._wait_until(target_ms)

        if self._stop.is_set():
            return RunResult(False, "stopped", "已停止", elapsed_seconds=time.time() - started)

        self._log("进入下单阶段")
        order = self._purchase_loop()
        if order is None:
            return RunResult(
                False,
                "stopped",
                "在成功下单前已停止",
                elapsed_seconds=time.time() - started,
            )

        message = "下单成功，请尽快完成支付"
        pay_url = ""
        pay_channel = ""
        qr_path = ""
        if self.config.auto_payment:
            try:
                pay_url, pay_channel, qr_path = self._prepare_payment(order)
                if pay_url:
                    message += f"（已生成{pay_channel or '支付'}支付码）"
                else:
                    message += "（未能自动生成支付码，请到小芒订单页支付）"
            except Exception as exc:  # payment failure must not hide a created order
                self._log(f"自动获取支付码失败：{exc}")
                message += "（自动获取支付码失败，请到小芒订单页支付）"

        self._log(f"订单已创建：order_id={order.order_id}, forder_id={order.forder_id}")
        if order.order_detail_url:
            self._log(f"订单详情：{order.order_detail_url}")
        if pay_url:
            self._log(f"支付链接已生成，请使用「{pay_channel}」扫码或打开")
        return RunResult(
            True,
            "success",
            message,
            order=order,
            pay_url=pay_url,
            pay_channel=pay_channel,
            qr_path=qr_path,
            elapsed_seconds=time.time() - started,
        )

    # ------------------------------------------------------------------
    # preflight
    # ------------------------------------------------------------------
    def _resolve_target_ms(self, product: TicketProduct) -> float | None:
        configured = parse_start_time(self.config.start_time)
        if configured is not None:
            return configured
        sale_ms = product.sale_start_ms()
        if sale_ms is not None:
            if sale_ms > self.client.server_now_ms():
                self._log(
                    "开售时间来自商品信息："
                    + datetime.fromtimestamp(sale_ms / 1000, CN_TZ).strftime(
                        "%Y-%m-%d %H:%M:%S"
                    )
                )
                return float(sale_ms)
            self._log("商品信息中的开售时间已过，立即运行")
            return None
        return None

    def _try_precheck(self) -> None:
        self._log("预检订单信息（不会创建订单）")
        try:
            precheck = self.client.check_order(
                self.config.goods_id,
                self.config.sku_id,
                self.config.goods_num,
            )
        except XiaomangAuthError:
            raise
        except XiaomangChallengeError:
            raise
        except XiaomangError as exc:
            self._log(f"预检未通过（稍后下单时重试）：{exc}")
            return
        self._context = extract_order_context(
            precheck,
            self._product,  # type: ignore[arg-type]
            self._sku,  # type: ignore[arg-type]
            self.client.credentials,
        )
        self._log("预检通过，已获取订单类型/实名要求")
        if self._context.need_idcard:
            required = self._context.required_viewers(self.config.goods_num)
            self._log(f"本单至少需要 {required} 位实名观演人")

    def _validate_precheck(self) -> None:
        if self._context is None:
            return
        if self._context.real_name_status == 1:
            raise XiaomangError("该商品需要先在小芒完成账号实名认证")
        required = self._context.required_viewers(self.config.goods_num)
        selected = len(self.config.viewer_ids or [])
        if required and selected < required:
            raise XiaomangError(
                f"该票档每个订单需要 {required} 位实名观演人，当前选择了 {selected} 位"
            )

    def _wait_until(self, target_ms: float) -> None:
        while not self._stop.is_set():
            remaining_ms = target_ms - self.client.server_now_ms()
            if remaining_ms <= 0:
                return
            if remaining_ms > 3000:
                sleep_for = min(1.0, remaining_ms / 1000.0)
            elif remaining_ms > 300:
                sleep_for = 0.05
            else:
                sleep_for = 0.005
            self._stop.wait(sleep_for)

    # ------------------------------------------------------------------
    # purchase retry loop
    # ------------------------------------------------------------------
    def _purchase_loop(self) -> OrderDetails | None:
        interval = self.config.interval_ms / 1000.0
        deadline = self.client.server_now_ms() + self.config.duration_minutes * 60_000
        self._prepared_payload = None
        self._prepared_client_order_type = "0"

        last_logged_stock: str | None = None
        while not self._stop.is_set():
            if self.client.server_now_ms() > deadline:
                self._log("已超过本次运行时长上限，停止重试")
                return None

            if not self.config.submit_at_start:
                product, sku, available = self._refresh_stock()
                state = (
                    f"{sku.store_count_text or '未知'} / buy_limit_count={sku.buy_limit_count}"
                    if sku
                    else "票档消失"
                )
                if state != last_logged_stock:
                    self._log(f"库存状态：{state}")
                    last_logged_stock = state
                if not available:
                    self._stop.wait(interval)
                    continue

            if self._context is None:
                self._try_precheck()
                if self._context is None:
                    self._stop.wait(interval)
                    continue
                self._validate_precheck()
                self._prepare_payload_for_submit()

            if self._prepared_payload is None:
                self._prepare_payload_for_submit()

            if self._stop.is_set():
                return None

            try:
                order = self._submit_once()
            except (XiaomangAuthError, XiaomangChallengeError, XiaomangRateLimitError):
                raise
            except XiaomangNetworkError as exc:
                raise XiaomangNetworkError(
                    "下单请求的网络结果不确定，已停止重试以避免重复下单；"
                    "请先到小芒订单列表确认，再决定是否重新运行"
                ) from exc
            except XiaomangError as exc:
                if self._is_terminal_order_error(exc):
                    raise
                self._log(f"下单未成功：{exc}")
                self._stop.wait(interval)
                continue

            return order

        return None

    def _refresh_stock(self) -> tuple[TicketProduct | None, TicketSku | None, bool]:
        try:
            product = self.client.get_product(self.config.goods_id)
        except XiaomangNetworkError as exc:
            self._log(f"刷新库存失败：{exc}")
            return None, None, False
        except XiaomangError as exc:
            self._log(f"刷新库存失败：{exc}")
            return None, None, False
        self._product = product
        sku = product.find_sku(self.config.sku_id)
        if sku is None:
            return product, None, False
        self._sku = sku
        return product, sku, sku.is_available(product.status)

    def _prepare_payload_for_submit(self) -> None:
        try:
            self._prepared_payload, self._prepared_client_order_type = self._build_payload()
        except ValueError as exc:
            raise XiaomangError(str(exc)) from exc

    def _build_payload(self) -> tuple[dict[str, Any], str]:
        if self._product is None or self._sku is None:
            raise XiaomangError("演出或票档信息尚未加载")
        context = self._context or extract_order_context(
            None, self._product, self._sku, self.client.credentials
        )
        payload = build_order_payload(
            self._product,
            self._sku,
            goods_num=self.config.goods_num,
            viewer_ids=self.config.viewer_ids,
            credentials=self.client.credentials,
            context=context,
            contact_phone=self.config.contact_phone,
            contact_iso_code=self.config.contact_iso_code,
            seat_ids=self.config.seat_ids,
            order_note=self.config.order_note,
        )
        return payload, context.order_type

    def _submit_once(self) -> OrderDetails:
        if self._prepared_payload is None:
            self._prepare_payload_for_submit()
        payload = self._prepared_payload
        order_type = self._prepared_client_order_type
        mode = self.config.order_mode

        if mode in {"auto", "queue"}:
            try:
                queue_data = self.client.create_queue_order(payload, order_type)
            except XiaomangError as exc:
                if mode == "auto" and self._queue_unavailable(exc):
                    self._log("订单队列不可用，切换到直接下单接口")
                    return self._submit_direct(payload, order_type)
                raise
            order = self._handle_queue_result(queue_data)
            if order is not None:
                return order
            raise XiaomangProtocolError("订单队列返回了未知状态")

        return self._submit_direct(payload, order_type)

    def _submit_direct(self, payload: Mapping[str, Any], order_type: str) -> OrderDetails:
        data = self.client.create_direct_order(payload, order_type)
        order = self.client.parse_order(data)
        if not order.order_id:
            raise XiaomangProtocolError("下单响应中没有订单号")
        return order

    def _handle_queue_result(self, data: dict[str, Any]) -> OrderDetails | None:
        status = data.get("order_status")
        if status is None and data.get("order_result") is not None:
            status = 0
        if status is not None:
            try:
                status_int = int(status)
            except (TypeError, ValueError):
                status_int = -1
        else:
            status_int = -1

        if status_int in _FALLBACK_DIRECT_CODES:
            self._log("订单队列要求回退，切换到直接下单接口")
            payload = self._prepared_payload or {}
            return self._submit_direct(payload, self._prepared_client_order_type)
        if status_int == 0:
            return self._order_from_result(data.get("order_result"))
        if status_int in {1, 2}:
            task_id = data.get("task_id")
            if not task_id:
                raise XiaomangProtocolError("订单排队响应缺少 task_id")
            return self._poll_queue(task_id, data)
        raise XiaomangError(
            f"订单队列返回未知状态：{status}",
            code=status,
            payload=data,
        )

    def _order_from_result(self, result: Any) -> OrderDetails:
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except ValueError as exc:
                raise XiaomangProtocolError("订单结果不是合法 JSON") from exc
        if not isinstance(result, dict):
            raise XiaomangProtocolError("订单结果为空")
        data = self.client.unwrap(result, context="订单队列结果")
        order = self.client.parse_order(data)
        if not order.order_id:
            raise XiaomangProtocolError("订单结果中没有订单号")
        return order

    def _poll_queue(self, task_id: Any, initial: dict[str, Any]) -> OrderDetails:
        poll_seconds = _DEFAULT_QUEUE_POLL_SECONDS
        try:
            poll_seconds = max(
                0.5,
                min(
                    5.0,
                    float(initial.get("poll_interval") or 1000) / 1000.0,
                ),
            )
        except (TypeError, ValueError):
            pass
        started = time.time()
        last_status: Any = None
        stop_noted = False
        self._log(f"订单进入队列，task_id={task_id}，等待平台处理")
        while time.time() - started < _MAX_QUEUE_POLL_SECONDS:
            if self._stop.is_set() and not stop_noted:
                self._log("排队任务已提交，停止操作不会撤销订单，继续等待队列结果")
                stop_noted = True
            data = self.client.query_order_task(task_id)
            status = data.get("order_status")
            if status != last_status:
                self._log(f"订单队列状态：{status}")
                last_status = status
            if status is not None:
                try:
                    status_int = int(status)
                except (TypeError, ValueError):
                    status_int = -1
            else:
                status_int = -1
            if status_int == 0:
                return self._order_from_result(data.get("order_result"))
            if status_int == 2:
                # The H5 keeps polling while the platform throttles the queue.
                try:
                    poll_seconds = max(
                        0.5,
                        min(
                            5.0,
                            float(data.get("poll_interval") or 1000) / 1000.0,
                        ),
                    )
                except (TypeError, ValueError):
                    pass
                time.sleep(poll_seconds)
                continue
            if status_int == 1:
                time.sleep(poll_seconds)
                continue
            if status_int in _FALLBACK_DIRECT_CODES:
                self._log("排队查询要求回退，切换到直接下单接口")
                return self._submit_direct(
                    self._prepared_payload or {},
                    self._prepared_client_order_type,
                )
            raise XiaomangError(
                f"订单队列失败：{data.get('order_result') or data}",
                code=status,
                payload=data,
            )
        raise XiaomangProtocolError("订单排队等待超过 10 分钟，请到小芒订单列表确认结果")

    def _queue_unavailable(self, exc: XiaomangError) -> bool:
        if exc.code in _FALLBACK_DIRECT_CODES:
            return True
        # 404/405 means the queue endpoint is not available for this account or
        # goods; no order was created so the direct endpoint is safe to try.
        return exc.code in {404, 405}

    def _is_terminal_order_error(self, exc: XiaomangError) -> bool:
        message = str(exc)
        return any(word in message for word in _TERMINAL_MESSAGE_WORDS)

    # ------------------------------------------------------------------
    # payment / helpers
    # ------------------------------------------------------------------
    def _prepare_payment(self, order: OrderDetails) -> tuple[str, str, str]:
        if not order.forder_id:
            return "", "", ""
        channels = self.client.payment_channels(order.forder_id)
        if not channels:
            return "", "", ""
        # Alipay H5 payment links work in a desktop/mobile browser. Keep WeChat
        # as a fallback because its H5 code can still be opened on a phone.
        ordered = sorted(
            channels,
            key=lambda channel: (
                0
                if channel.pay_code in {"alipay", "huabei"}
                else 1
                if channel.pay_code == "wechat"
                else 2
            ),
        )
        last_error: XiaomangError | None = None
        for channel in ordered:
            try:
                data = self.client.payment_code(
                    forder_id=order.forder_id,
                    order_id=order.order_id,
                    pay_code=channel.pay_code,
                    return_url=order.order_detail_url,
                )
            except XiaomangError as exc:
                last_error = exc
                self._log(f"获取 {channel.pay_name} 支付码失败：{exc}")
                continue
            url = self._extract_payment_url(data)
            if not url:
                self._log(f"{channel.pay_name} 响应中没有支付链接")
                continue
            qr_path = self._write_qr(url)
            return url, channel.pay_name, qr_path
        if last_error:
            raise last_error
        return "", "", ""

    @staticmethod
    def _extract_payment_url(data: Any) -> str:
        candidates: list[Any] = [data]
        if isinstance(data, dict):
            candidates.extend([data.get("data"), data.get("result")])
            for key in ("url", "pay_url", "code_url", "qr_code"):
                value = data.get(key)
                if isinstance(value, str) and value:
                    return value
        for candidate in list(candidates):
            if isinstance(candidate, str):
                text = candidate.strip()
                if text.startswith(("http://", "https://", "weixin://", "alipays://")):
                    return text
                if text.startswith("{"):
                    try:
                        parsed = json.loads(text)
                    except ValueError:
                        continue
                    url = TicketRunner._extract_payment_url(parsed)
                    if url:
                        return url
            elif isinstance(candidate, dict):
                for key in ("url", "pay_url", "code_url", "qr_code"):
                    value = candidate.get(key)
                    if isinstance(value, str) and value:
                        return value
                nested = candidate.get("data")
                if nested is not None and nested is not candidate:
                    url = TicketRunner._extract_payment_url(nested)
                    if url:
                        return url
        if isinstance(data, dict):
            raw = data.get("data")
            if isinstance(raw, str) and raw.strip():
                parsed_url = urlparse(raw.strip())
                if parsed_url.scheme and parsed_url.netloc:
                    return raw.strip()
        return ""

    def _write_qr(self, url: str) -> str:
        try:
            import qrcode
        except Exception:
            return ""
        try:
            self.store.ensure_dir()
            qr_dir = self.store.root / "payment_qr"
            qr_dir.mkdir(parents=True, exist_ok=True)
            path = qr_dir / f"order-{datetime.now(CN_TZ).strftime('%Y%m%d-%H%M%S')}.png"
            image = qrcode.make(url)
            image.save(str(path))
            return str(path)
        except Exception:
            return ""

    def _save_session(self) -> None:
        try:
            self.store.save(self.client.capture_session())
        except OSError as exc:
            self._log(f"保存登录状态失败（不影响当前运行）：{exc}")


class RunManager:
    """Owns the single background run and exposes a small polling surface."""

    def __init__(self, store: CredentialStore) -> None:
        self.store = store
        self._lock = threading.Lock()
        self._logs: deque[str] = deque(maxlen=2000)
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._credentials: Credentials | None = None
        self._result: RunResult | None = None
        self._config: RunConfig | None = None
        self._state = "idle"
        self._error = ""

    def is_running(self) -> bool:
        with self._lock:
            return bool(self._thread and self._thread.is_alive())

    def start(self, config: RunConfig) -> None:
        config = config.normalized()
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise XiaomangError("当前已有抢票任务在运行")
            credentials = self.store.load()
            if not credentials.is_logged_in:
                raise XiaomangAuthError("请先登录小芒账号")
            self._credentials = credentials
            self._config = config
            self._logs.clear()
            self._result = None
            self._error = ""
            self._state = "running"
            self._stop_event = threading.Event()
            self._thread = threading.Thread(
                target=self._worker,
                args=(config, credentials, self._stop_event),
                name="xiaomang-ticket-runner",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stop_event.set()
            if (
                self._thread
                and not self._thread.is_alive()
                and self._result is None
            ):
                self._state = "stopped"

    def result(self) -> RunResult | None:
        with self._lock:
            return self._result

    def state(self) -> str:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return "running"
            return self._state

    def logs(self) -> str:
        with self._lock:
            return "\n".join(self._logs)

    def snapshot(self) -> tuple[str, str, RunResult | None]:
        with self._lock:
            return self._state, "\n".join(self._logs), self._result

    def wait(self, timeout: float | None = None) -> RunResult | None:
        thread = self._thread
        if thread:
            thread.join(timeout)
        return self.result()

    def _log(self, message: str) -> None:
        line = f"[{now_text()}] {message}"
        with self._lock:
            self._logs.append(line)
        try:
            from loguru import logger

            logger.info(message)
        except Exception:
            pass

    def _worker(
        self,
        config: RunConfig,
        credentials: Credentials,
        stop_event: threading.Event,
    ) -> None:
        client = XiaomangClient(credentials)
        runner = TicketRunner(
            config,
            client,
            self.store,
            log=self._log,
            stop_event=stop_event,
        )
        result: RunResult
        try:
            result = runner.run()
        except XiaomangChallengeError as exc:
            result = RunResult(
                False,
                "failed",
                f"{exc}。请先在浏览器登录小芒并完成验证，再导入登录态（ticket/uuid）。",
            )
            self._log(result.message)
        except XiaomangAuthError as exc:
            result = RunResult(
                False,
                "failed",
                f"{exc}。登录可能已过期，请重新登录或导入最新登录态。",
            )
            self._log(result.message)
        except XiaomangError as exc:
            result = RunResult(False, "failed", str(exc))
            self._log(f"运行失败：{exc}")
        except Exception as exc:  # noqa: BLE001 - keep the UI alive on bugs
            result = RunResult(False, "failed", f"未知错误：{exc}")
            self._log(f"未处理的异常：{exc!r}")

        with self._lock:
            self._result = result
            self._state = result.state
            self._error = "" if result.success else result.message
        try:
            self.store.save(client.capture_session())
        except Exception:
            pass


__all__ = [
    "CN_TZ",
    "RunConfig",
    "RunManager",
    "RunResult",
    "TicketRunner",
    "now_text",
    "parse_start_time",
]
