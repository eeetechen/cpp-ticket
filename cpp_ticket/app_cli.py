"""Command-line workflow for the native AllCPP App ordering mode."""

from __future__ import annotations

import argparse
import json
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .app_auth import AppAuthClient
from .app_client import AppCppClient
from .constants import (
    APP_CONFIG_FILE,
    DEFAULT_DURATION_MINUTES,
    DEFAULT_WARMUP_SECONDS,
    MAX_DURATION_MINUTES,
    MAX_INTERVAL_MS,
    MAX_WARMUP_SECONDS,
    MIN_INTERVAL_MS,
    PAY_CHANNELS,
)
from .exceptions import CppError
from .har_import import HarImportError, import_har_auth
from .models import RunConfig, RunResult, TicketType, format_time_ms
from .notify import NotificationConfig, TicketNotifier
from .runner import CN_TZ, TicketRunner, now_text, parse_start_time
from .store import CredentialStore, write_private_json

APP_CONFIG_SCHEMA = "cpp-ticket/app-config"
APP_CONFIG_VERSION = 1
APP_CONFIG_NOTICE = "此配置仅用于本机 App 原生抢票，包含购票人 ID；不包含 Cookie/token，请勿分享。"


def _store() -> CredentialStore:
    return CredentialStore()


def _client(store: CredentialStore) -> AppCppClient:
    return AppCppClient(store.load(), profile=store.load_app_profile())


def _close_quietly(client: Any) -> None:
    close = getattr(client, "close", None)
    if callable(close):
        close()


_LOGIN_HINT = (
    "尚未登录 App 会话。请运行 `./cpp-app login`、`./cpp-ui` 或 `./cpp-app import-har <抓包.har>`。"
)


def _print_error(message: str) -> None:
    print(f"错误：{message}", file=sys.stderr)


def _verify_status(store: CredentialStore) -> int:
    credentials = store.load()
    if not credentials.is_logged_in:
        _print_error(_LOGIN_HINT)
        return 1
    client = _client(store)
    try:
        credentials = client.sync_user()
    except CppError as exc:
        _print_error(f"登录态校验失败：{exc}")
        return 1
    finally:
        _close_quietly(client)
    store.save(credentials)
    profile = client.profile
    print(
        f"协议：原生 App（{profile.mobile_source} {profile.app_version}，设备 {profile.device_version}）"
    )
    print(f"状态：登录有效；用户 ID {credentials.user_id}；账号状态 {credentials.account_status}")
    name = credentials.nickname or credentials.account
    if name:
        print(f"账号：{name}")
    if credentials.account_status == 2:
        print("提醒：账号尚未完成答题，无法购票；请先在官方 App 完成答题。")
    return 0


def cmd_import_har(args: argparse.Namespace) -> int:
    store = _store()
    try:
        credentials, profile, summary = import_har_auth(args.har)
    except HarImportError as exc:
        _print_error(str(exc))
        return 1
    store.save(credentials)
    store.save_app_profile(profile)
    print(
        f"已导入 App {profile.app_version} 风格的抓包登录态："
        f"抓包记录 #{summary.source_entry_index}，{summary.captured_at}"
    )
    print(
        f"设备头：{profile.mobile_source} {profile.app_version} / {profile.device_version}；Cookie 名称：{', '.join(summary.cookie_names)}"
    )
    print(f"凭据只写入本机私有目录：{store.root}（权限 600）")
    print("正在做一次只读校验...")
    return _verify_status(store)


def cmd_status(args: argparse.Namespace) -> int:
    del args
    return _verify_status(_store())


def cmd_login(args: argparse.Namespace) -> int:
    """Explicit interactive native App SMS login (sends a real SMS)."""

    del args
    if not _interactive():
        _print_error("短信登录需要在交互终端运行 `./cpp-app login`，或直接在打开的本地网页上登录。")
        return 1
    store = _store()
    auth = AppAuthClient(profile=store.load_app_profile())
    try:
        print("正在按抓包流程初始化原生 App 匿名会话...")
        auth.bootstrap()
        phone = input("请输入 AllCPP 手机号：").strip()
        if not phone:
            _print_error("未输入手机号")
            return 1
        if not auth.check_phone(phone):
            _print_error("该手机号未查到已注册账号，请检查后重试")
            return 1
        print("正在请求原生短信验证码（会向手机发送真实短信）...")
        print(auth.send_sms_code(phone))
        code = input("请输入收到的短信验证码：").strip()
        if not code:
            _print_error("未输入验证码")
            return 1
        credentials = auth.login_with_code(phone, code)
        verifier = AppCppClient(credentials, profile=auth.profile)
        try:
            credentials = verifier.sync_user()
        finally:
            verifier.close()
        store.save(credentials)
        store.save_app_profile(auth.profile)
        print("原生 App 短信登录成功；会话已保存到本机私有目录（权限 600）。")
        print(f"当前账号：{credentials.nickname or credentials.account or credentials.user_id}")
        return 0
    except (CppError, EOFError, KeyboardInterrupt) as exc:
        _print_error(str(exc) if isinstance(exc, CppError) else "已取消登录")
        return 1
    finally:
        auth.close()


def _load_ticket_data(client: AppCppClient, event_id: int) -> tuple[str, list[TicketType]]:
    try:
        event = client.get_event(event_id)
        data = client.get_ticket_data(event_id)
    except CppError as exc:
        raise CppError(str(exc)) from exc
    name = data.name or event.name or str(event_id)
    return name, data.tickets


def _print_tickets(event_name: str, tickets: list[TicketType]) -> None:
    print(f"活动：{event_name}")
    print("序号 | 票档 ID | 名称 | 价格 | 余票 | 限购/已锁 | 实名 | 开售时间（北京时间）")
    for index, ticket in enumerate(tickets, 1):
        limit = ticket.purchase_num or "-"
        locked = ticket.lock_num or 0
        sale = format_time_ms(ticket.sell_start_ms) or "未公布"
        print(
            f"{index} | {ticket.id} | {ticket.name} | ¥{ticket.price_yuan} | "
            f"{ticket.remainder} | {limit}/{locked} | {'是' if ticket.realname_auth else '否'} | {sale}"
        )


def cmd_tickets(args: argparse.Namespace) -> int:
    store = _store()
    credentials = store.load()
    if not credentials.is_logged_in:
        _print_error(_LOGIN_HINT)
        return 1
    client = _client(store)
    try:
        event_name, tickets = _load_ticket_data(client, int(args.event))
    except CppError as exc:
        _print_error(f"读取票档失败：{exc}")
        return 1
    finally:
        _close_quietly(client)
    _print_tickets(event_name, tickets)
    return 0


def cmd_purchasers(args: argparse.Namespace) -> int:
    del args
    store = _store()
    credentials = store.load()
    if not credentials.is_logged_in:
        _print_error(_LOGIN_HINT)
        return 1
    client = _client(store)
    try:
        purchasers = client.get_purchasers()
    except CppError as exc:
        _print_error(f"读取购票人失败：{exc}")
        return 1
    finally:
        _close_quietly(client)
    if not purchasers:
        print("账号下没有常用购票人；请先在官方 App 的「购票人管理」添加实名信息。")
    else:
        print("序号 | 购票人 ID | 姓名/脱敏证件/脱敏手机")
        for index, buyer in enumerate(purchasers, 1):
            print(f"{index} | {buyer.id} | {buyer.label}")
        print("这些是本机个人资料，请勿截图分享；准备配置时需使用购票人 ID 或向导序号。")
    return 0


def _print_notification_status(store: CredentialStore) -> None:
    config = store.load_notification_config()
    print(f"通知渠道：{config.channel_summary}")
    print(f"触发事件：{', '.join(config.events) or '无'}")
    print(
        f"远程送达重试：最多 {config.retries} 次/渠道，指数退避 {config.backoff_seconds:g}s 起；"
        f"HTTP 超时 连接 {config.connect_timeout:g}s / 读取 {config.read_timeout:g}s"
    )
    for issue in config.validation_issues():
        print(f"提醒：{issue}")
    if config.local_enabled:
        print(
            "本机通知：已开启"
            + ("（macOS 使用 Glass 提示音；其他系统仅终端响铃）" if config.sound else "（静音）")
        )
    else:
        print("本机通知：已关闭")
    print("通知内容只包含通用结果与官方 App 操作提示，不包含账号、购票人、订单号或支付信息。")
    if store.notification_config_path.is_file():
        print(f"配置文件：{store.notification_config_path}（仅本人可读）")
    else:
        print("尚未写入通知配置；当前使用默认值（本机通知开启，无需远程 token）。")


def cmd_notify_status(args: argparse.Namespace) -> int:
    del args
    _print_notification_status(_store())
    return 0


def cmd_notify_set(args: argparse.Namespace) -> int:
    store = _store()
    data = store.load_notification_config().to_dict()
    if args.local is not None:
        data["local_enabled"] = args.local
    if args.sound is not None:
        data["sound"] = args.sound
    if args.clear_remote:
        for key in (
            "bark_token",
            "serverchan_key",
            "pushplus_token",
            "ntfy_url",
            "ntfy_username",
            "ntfy_password",
            "telegram_bot_token",
            "telegram_chat_id",
            "telegram_http_proxy",
        ):
            data[key] = ""
    for arg_name, key in (
        ("bark_token", "bark_token"),
        ("serverchan_key", "serverchan_key"),
        ("pushplus_token", "pushplus_token"),
        ("ntfy_url", "ntfy_url"),
        ("ntfy_username", "ntfy_username"),
        ("ntfy_password", "ntfy_password"),
        ("telegram_bot_token", "telegram_bot_token"),
        ("telegram_chat_id", "telegram_chat_id"),
        ("telegram_http_proxy", "telegram_http_proxy"),
    ):
        value = getattr(args, arg_name, None)
        if value is not None:
            data[key] = value
    if args.events is not None:
        data["events"] = args.events
    if args.retries is not None:
        data["retries"] = args.retries
    if args.backoff_seconds is not None:
        data["backoff_seconds"] = args.backoff_seconds
    config = NotificationConfig.from_mapping(data).normalized()
    issues = config.validation_issues()
    if issues:
        for issue in issues:
            _print_error(issue)
        return 1
    try:
        store.save_notification_config(config)
    except OSError as exc:
        _print_error(f"保存通知配置失败：{exc}")
        return 1
    print("已保存通知配置（仅本人可读）。")
    _print_notification_status(store)
    print("下一步可运行 `./cpp-app notify test` 验证送达；测试会触发一次本机/远程通知。")
    return 0


def cmd_notify_test(args: argparse.Namespace) -> int:
    del args
    store = _store()
    config = store.load_notification_config()
    issues = config.validation_issues()
    if issues:
        for issue in issues:
            _print_error(issue)
        print("请先用 `./cpp-app notify set ...` 修正通知配置。")
        return 1
    notifier = TicketNotifier(config, log=print)
    if not notifier.channel_ids:
        _print_error(
            "没有可用的通知渠道；请开启本机通知或配置 Bark/Server酱/PushPlus/ntfy/Telegram。"
        )
        return 1
    print(f"将向 {len(notifier.channel_ids)} 个渠道发送测试通知（各渠道独立重试）。")
    results = notifier.send(
        "AllCPP 通知测试",
        "这是一条通知渠道测试，不代表抢票结果。",
    )
    delivered = sum(1 for result in results if result.ok)
    print(f"通知测试完成：{delivered}/{len(results)} 个渠道送达。")
    return 0 if delivered else 1


def build_app_config_payload(config: RunConfig) -> dict[str, Any]:
    normalized = config.normalized()
    return {
        "schema": APP_CONFIG_SCHEMA,
        "version": APP_CONFIG_VERSION,
        "protocol": "app-ios",
        "created_at": datetime.now(CN_TZ).isoformat(timespec="seconds"),
        "notice": APP_CONFIG_NOTICE,
        "config": normalized.to_dict(),
    }


def load_app_config(path: str | Path) -> RunConfig:
    target = Path(path).expanduser()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"无法读取 App 配置：{exc}") from exc
    except ValueError as exc:
        raise ValueError("App 配置文件不是合法 JSON") from exc
    if not isinstance(raw, dict):
        raise ValueError("App 配置文件不是 JSON 对象")
    if raw.get("schema") not in {APP_CONFIG_SCHEMA, None}:
        raise ValueError("不是 App 原生抢票配置文件（schema 不匹配）")
    if raw.get("protocol") not in {"app-ios", "app", None}:
        raise ValueError("该配置不是原生 App 协议配置")
    data = raw.get("config", raw)
    if not isinstance(data, dict):
        raise ValueError("App 配置缺少 config 对象")
    config = RunConfig.from_dict(data).normalized()
    if config.event_id <= 0 or config.ticket_type_id <= 0:
        raise ValueError("App 配置缺少有效的活动 ID 或票档 ID")
    if config.payment_channel != "alipay":
        raise ValueError("App 配置支付通道必须是 alipay（原生 App 当前仅实现了支付宝下单）")
    return config


def _default_config_path(store: CredentialStore) -> Path:
    return store.root / APP_CONFIG_FILE


def _interactive() -> bool:
    return bool(getattr(sys.stdin, "isatty", lambda: False)())


def _ask(prompt: str, default: str = "") -> str:
    suffix = f"（默认 {default}）" if default != "" else ""
    answer = input(f"{prompt}{suffix}：").strip()
    return answer or default


def _ticket_by_id(tickets: list[TicketType], ticket_id: int) -> TicketType | None:
    return next((ticket for ticket in tickets if ticket.id == ticket_id), None)


def _parse_buyer_ids(raw: str) -> list[int]:
    values: list[int] = []
    for token in raw.replace("，", ",").split(","):
        token = token.strip()
        if not token:
            continue
        try:
            value = int(token)
        except ValueError as exc:
            raise ValueError(f"购票人参数包含非数字：{token}") from exc
        if value > 0 and value not in values:
            values.append(value)
    return values


def _select_ticket(
    tickets: list[TicketType], args: argparse.Namespace, interactive: bool
) -> TicketType | None:
    if args.ticket is not None:
        selected = _ticket_by_id(tickets, int(args.ticket))
        if selected is None:
            _print_error(f"票档 {args.ticket} 不在活动当前票档中")
        return selected
    if not interactive:
        _print_error("非交互模式必须指定 --ticket <票档ID>")
        return None
    while True:
        answer = _ask("请输入要抢的票档序号或票档 ID")
        if not answer:
            print("请输入序号或票档 ID。")
            continue
        if answer.isdigit() and 1 <= int(answer) <= len(tickets):
            return tickets[int(answer) - 1]
        if answer.isdigit():
            selected = _ticket_by_id(tickets, int(answer))
            if selected is not None:
                return selected
        print("无效选择，请重新输入。")


def _select_buyers(
    client: AppCppClient,
    ticket: TicketType,
    count: int,
    args: argparse.Namespace,
    interactive: bool,
) -> list[int] | None:
    """Return selected buyer IDs or None if validation failed; prints errors."""

    if not ticket.realname_auth:
        if args.buyer_id:
            try:
                raw = _parse_buyer_ids(args.buyer_id)
            except ValueError as exc:
                _print_error(str(exc))
                return None
            if len(raw) > count:
                _print_error("购票人数量不能多于购票数量")
                return None
            return raw
        return []

    try:
        purchasers = client.get_purchasers()
    except CppError as exc:
        _print_error(f"读取常用购票人失败：{exc}")
        return None
    if not purchasers:
        _print_error("该票档需要实名购票人，但账号下没有常用购票人；请先在官方 App 添加。")
        return None
    if not args.buyer_id and not interactive:
        _print_error("实名票档必须指定 --buyer-id <购票人ID>（可先用 `./cpp-app purchasers` 查看）")
        return None

    if not args.buyer_id:
        print("请选择实名购票人（开售后不可修改）：")
        for index, buyer in enumerate(purchasers, 1):
            print(f"  {index}. ID {buyer.id}：{buyer.label}")
        chosen: list[int] = []
        while len(chosen) < count:
            raw = _ask(f"请输入第 {len(chosen) + 1} 位购票人的序号或 ID")
            if not raw:
                print("请选择购票人；输入 q 可取消。")
                continue
            if raw.lower() == "q":
                _print_error("已取消选择购票人")
                return None
            if not raw.isdigit():
                print("请输入数字序号或购票人 ID。")
                continue
            value = int(raw)
            if 1 <= value <= len(purchasers):
                buyer_id = purchasers[value - 1].id
            else:
                buyer_id = value
            if buyer_id not in {buyer.id for buyer in purchasers}:
                print("找不到该购票人 ID，请重新输入。")
                continue
            if buyer_id in chosen:
                print("同一位购票人不能重复选择。")
                continue
            chosen.append(buyer_id)
        return chosen

    try:
        chosen = _parse_buyer_ids(args.buyer_id)
    except ValueError as exc:
        _print_error(str(exc))
        return None
    if len(chosen) != count:
        _print_error(f"该票档需要实名，购票人数量必须等于购票数量 {count}（当前 {len(chosen)}）")
        return None
    available = {buyer.id for buyer in purchasers}
    missing = [buyer_id for buyer_id in chosen if buyer_id not in available]
    if missing:
        _print_error("以下购票人 ID 不在账号的常用购票人列表中：" + ", ".join(map(str, missing)))
        return None
    return chosen


def cmd_prepare(args: argparse.Namespace) -> int:
    store = _store()
    client = _client(store)
    try:
        return _cmd_prepare_with_client(store, client, args)
    finally:
        _close_quietly(client)


def _cmd_prepare_with_client(
    store: CredentialStore, client: AppCppClient, args: argparse.Namespace
) -> int:
    try:
        client.sync_user()
        event_name, tickets = _load_ticket_data(client, int(args.event))
    except CppError as exc:
        _print_error(f"读取活动/账号失败：{exc}")
        return 1
    if not tickets:
        _print_error("该活动目前没有票档")
        return 1
    _print_tickets(event_name, tickets)
    interactive = _interactive()
    ticket = _select_ticket(tickets, args, interactive)
    if ticket is None:
        return 1
    max_buy = max(1, (ticket.purchase_num - ticket.lock_num) if ticket.purchase_num else 4)
    if args.count is not None:
        count = int(args.count)
    elif interactive:
        raw = _ask("购票数量", "1")
        if not raw.isdigit():
            _print_error("购票数量必须是正整数")
            return 1
        count = int(raw)
    else:
        count = 1
    if count < 1 or count > max_buy:
        _print_error(f"该票档最多可购 {max_buy} 张，当前填写 {count}")
        return 1
    buyer_ids = _select_buyers(client, ticket, count, args, interactive)
    if buyer_ids is None:
        return 1

    default_start = ticket.sale_start_text
    if args.start is not None:
        start_time = str(args.start).strip()
        if start_time.lower() in {"now", "immediate", "立即"}:
            start_time = ""
    elif interactive:
        start_time = _ask(
            "开售时间（北京时间；留空使用接口开售时间）",
            default_start,
        )
    else:
        start_time = default_start
    if start_time:
        try:
            parse_start_time(start_time)
        except ValueError as exc:
            _print_error(str(exc))
            return 1

    if args.mode is not None:
        mode = args.mode
    elif interactive:
        print("下单模式：1 = 开售瞬间直接提交（预售推荐）；2 = 先查余票、有票才提交（回流/捡漏）")
        selected_mode = _ask("请选择模式", "1")
        mode = "stock" if selected_mode == "2" else "submit"
        if selected_mode not in {"1", "2"}:
            _print_error("模式无效，只能为 submit 或 stock")
            return 1
    else:
        mode = "submit"
    submit_at_start = mode == "submit"

    default_interval = 500 if submit_at_start else 1500
    if args.interval_ms is not None:
        interval_ms = int(args.interval_ms)
    elif interactive:
        raw = _ask("重试/轮询间隔（毫秒）", str(default_interval))
        try:
            interval_ms = int(raw)
        except ValueError:
            _print_error("重试间隔必须是整数毫秒")
            return 1
    else:
        interval_ms = default_interval
    if not MIN_INTERVAL_MS <= interval_ms <= MAX_INTERVAL_MS:
        _print_error(f"重试间隔需在 {MIN_INTERVAL_MS}–{MAX_INTERVAL_MS} 毫秒之间")
        return 1

    if args.duration_minutes is not None:
        duration = int(args.duration_minutes)
    elif interactive:
        raw = _ask("最长运行时间（分钟）", str(DEFAULT_DURATION_MINUTES))
        if not raw.isdigit():
            _print_error("最长运行时间必须是正整数")
            return 1
        duration = int(raw)
    else:
        duration = DEFAULT_DURATION_MINUTES
    if not 1 <= duration <= MAX_DURATION_MINUTES:
        _print_error(f"最长运行时间需在 1–{MAX_DURATION_MINUTES} 分钟之间")
        return 1

    warmup_value = getattr(args, "warmup_seconds", None)
    warmup_seconds = DEFAULT_WARMUP_SECONDS if warmup_value is None else int(warmup_value)
    if not 0 <= warmup_seconds <= MAX_WARMUP_SECONDS:
        _print_error(f"开售复检提前秒数需在 0–{MAX_WARMUP_SECONDS} 之间")
        return 1

    config = RunConfig(
        event_id=int(args.event),
        ticket_type_id=ticket.id,
        ticket_name=ticket.name,
        event_name=event_name,
        count=count,
        purchaser_ids=buyer_ids,
        start_time=start_time,
        interval_ms=interval_ms,
        duration_minutes=duration,
        warmup_seconds=warmup_seconds,
        payment_channel="alipay",
        submit_at_start=submit_at_start,
    ).normalized()
    target = Path(args.output).expanduser() if args.output else _default_config_path(store)
    try:
        target = write_private_json(target, build_app_config_payload(config))
    except OSError as exc:
        _print_error(f"保存配置失败：{exc}")
        return 1
    print("\n已保存 App 原生抢票配置（仅本人可读）：" + str(target))
    _print_config_summary(config)
    print("\n下一步：")
    print(f"  1. 只读预检：./cpp-app preflight --config '{target}'")
    print(f"  2. 真正启动：./cpp-app run --config '{target}' --live")
    print("开售后请留在官方 CPP App 的「待付款」页面，收到成功提示立即付款。")
    return 0


def _print_config_summary(config: RunConfig) -> None:
    event_name = config.event_name or str(config.event_id)
    mode = "开售瞬间直接提交" if config.submit_at_start else "先查余票再提交"
    interval = config.interval_ms
    start = config.start_time or "使用接口票档时间/立即"
    print(
        f"活动/票档：{event_name}（{config.event_id}） / {config.ticket_name or config.ticket_type_id}（{config.ticket_type_id}）"
    )
    print(
        f"数量：{config.count}；购票人 ID：{', '.join(map(str, config.purchaser_ids)) or '无需实名'}"
    )
    print(f"开始时间：{start}（按北京时间解析；空值跟随接口时间）")
    print(f"模式：{mode}；间隔：{interval}ms；最长：{config.duration_minutes} 分钟")
    warmup = (
        f"开售复检提前 {config.warmup_seconds} 秒" if config.warmup_seconds else "关闭开售前复检"
    )
    print(f"开售检测：{warmup}；到点若接口未开票/售罄会继续检测并按间隔重试")
    print(
        f"支付：{PAY_CHANNELS.get(config.payment_channel, config.payment_channel)}（仅创建订单，不自动扣款）"
    )


def _preflight(store: CredentialStore, config: RunConfig) -> tuple[bool, list[str], list[str]]:
    info: list[str] = []
    problems: list[str] = []
    client = _client(store)
    try:
        credentials = client.sync_user()
        store.save(credentials)
        info.append(
            f"登录有效：用户 ID {credentials.user_id}，账号状态 {credentials.account_status}"
        )
        if credentials.account_status == 2:
            problems.append("账号尚未完成答题，不能购票")
        event_name, tickets = _load_ticket_data(client, config.event_id)
        ticket = _ticket_by_id(tickets, config.ticket_type_id)
        if ticket is None:
            problems.append(f"票档 {config.ticket_type_id} 不在当前活动的票档列表中")
            return False, info, problems
        info.append(
            f"活动/票档：{event_name} / {ticket.name}；单价 ¥{ticket.price_yuan}；"
            f"余票 {ticket.remainder}；限购 {ticket.purchase_num or '-'}；已锁 {ticket.lock_num}"
        )
        if not config.submit_at_start and ticket.remainder < config.count:
            info.append(f"当前余票 {ticket.remainder} 少于 {config.count}，将等待回流票")
        if ticket.purchase_num and ticket.purchase_num - ticket.lock_num < config.count:
            problems.append(
                f"该票档每人限购 {ticket.purchase_num} 张且已锁 {ticket.lock_num} 张，不能购买 {config.count} 张"
            )
        if ticket.sell_end_ms and config.submit_at_start:
            now_ms = int(client.now() * 1000)
            if now_ms > ticket.sell_end_ms:
                info.append(
                    "接口显示本票档销售时段已结束；如为人工指定第二波，请以服务端实际放票为准"
                )
        try:
            buyers = client.get_purchasers()
        except CppError as exc:
            problems.append(f"读取常用购票人失败：{exc}")
            buyers = []
        by_id = {buyer.id: buyer for buyer in buyers}
        if ticket.realname_auth:
            if len(config.purchaser_ids) != config.count:
                problems.append(
                    f"实名票档必须选择恰好 {config.count} 位购票人（当前 {len(config.purchaser_ids)}）"
                )
            missing = [buyer_id for buyer_id in config.purchaser_ids if buyer_id not in by_id]
            if missing:
                problems.append("以下购票人不在账号列表中：" + ", ".join(map(str, missing)))
            else:
                labels = [
                    f"{buyer_id}（{by_id[buyer_id].label}）"
                    for buyer_id in config.purchaser_ids
                    if buyer_id in by_id
                ]
                if labels:
                    info.append("已选购票人：" + "；".join(labels))
        elif len(config.purchaser_ids) > config.count:
            problems.append("购票人数量多于购票数量")
        if config.start_time:
            try:
                target_ms = parse_start_time(config.start_time)
                info.append(f"计划开始时间：{config.start_time}（北京时间）")
                relative = target_ms - int(client.now() * 1000)
                if relative > 1000:
                    info.append(f"距计划开始约 {relative / 1000:.0f} 秒")
                else:
                    info.append("计划开始时间已到或已过，启动后会立即进入下单/轮询流程")
            except ValueError as exc:
                problems.append(str(exc))
    except CppError as exc:
        problems.append(f"读取账号或活动接口失败：{exc}")
    finally:
        _close_quietly(client)
    return not problems, info, problems


def cmd_preflight(args: argparse.Namespace) -> int:
    store = _store()
    path = Path(args.config).expanduser() if args.config else _default_config_path(store)
    try:
        config = load_app_config(path)
    except ValueError as exc:
        _print_error(str(exc))
        return 1
    print(f"配置文件：{path}")
    _print_config_summary(config)
    notify_config = store.load_notification_config()
    print(
        f"通知渠道：{notify_config.channel_summary}；触发事件：{', '.join(notify_config.events) or '无'}"
    )
    for issue in notify_config.validation_issues():
        print(f"  ! 通知配置提醒：{issue}（不影响下单，可稍后修正）")
    print("正在只读预检（不会提交订单）...")
    ok, info, problems = _preflight(store, config)
    for line in info:
        print(f"  ✓ {line}")
    for line in problems:
        print(f"  ✗ {line}")
    if ok:
        print("预检通过。真正开抢仍必须显式使用 `./cpp-app run --live`；预检本身不会下单。")
        return 0
    print("预检未通过，请先修正上面的问题。", file=sys.stderr)
    return 1


def _print_run_result(result: RunResult) -> None:
    print(
        f"结束状态：{result.state}；请求次数：{result.attempts}；耗时：{result.elapsed_seconds:.1f}s"
    )
    print(f"结果：{result.message}")
    if result.success:
        if result.order_id:
            print(f"订单号：{result.order_id}")
        if result.payment_file:
            print(f"支付信息已保存到私有文件：{result.payment_file}")
        print("现在立刻打开手机上的官方 CPP App →「我的票单」→「待付款」，核对场次并完成支付。")
        print("本工具不会自动付款；支付信息/订单有时效，请勿分享支付文件。")
    elif result.state == "uncertain":
        print(
            "⚠️ 下单结果不确定。请不要重新运行本命令；立即打开官方 CPP App →「我的票单」→「待付款」核实。"
        )
    elif result.state == "blocked":
        print("平台要求答题或人机校验。请到官方 App 手动处理，不要重复刷请求。")


def cmd_run(args: argparse.Namespace) -> int:
    store = _store()
    path = Path(args.config).expanduser() if args.config else _default_config_path(store)
    try:
        config = load_app_config(path)
    except ValueError as exc:
        _print_error(str(exc))
        return 1
    print(f"配置文件：{path}")
    _print_config_summary(config)
    if not args.live:
        print("演练模式：未发送任何下单请求。确认配置无误后，加 --live 才会真正等待并提交订单。")
        return 0
    credentials = store.load()
    if not credentials.is_logged_in:
        _print_error(_LOGIN_HINT)
        return 1
    stop_event = threading.Event()
    client = _client(store)

    def log(message: str) -> None:
        print(f"[{now_text()}] {message}", flush=True)

    print("⚠️ 已启用 --live：到达计划时间后会真实提交订单，且可能占用购买额度。", flush=True)
    print("请保持电脑不休眠；成功或进入不确定状态后，立刻到官方 App 的「待付款」核对。", flush=True)
    notify_config = store.load_notification_config()
    print(
        f"通知渠道：{notify_config.channel_summary}；触发事件：{', '.join(notify_config.events) or '无'}",
        flush=True,
    )
    notifier = TicketNotifier(notify_config, log=log)
    runner = TicketRunner(
        config,
        client,
        store,
        log=log,
        stop_event=stop_event,
        notifier=notifier,
    )
    try:
        result = runner.run()
    except KeyboardInterrupt:
        stop_event.set()
        print(
            "\n收到中断。若最后一条日志已经显示正在提交订单，请立即到官方 App 的「待付款」核实，不要重复运行。"
        )
        return 130
    finally:
        client.close()
    _print_run_result(result)
    if result.success:
        return 0
    if result.state == "uncertain":
        return 2
    return 1


def add_app_parser(subparsers: argparse._SubParsersAction) -> argparse.ArgumentParser:
    app = subparsers.add_parser(
        "app",
        help="原生 App 下单模式（默认先用抓包导入会话，再准备/预检/启动）",
    )
    app_sub = app.add_subparsers(dest="app_command", required=True)

    imp = app_sub.add_parser("import-har", help="从 Stream HAR 抓包导入 App 登录态（只读校验）")
    imp.add_argument("har", help="Stream 导出的 .har 文件路径")
    imp.set_defaults(handler=cmd_import_har)

    status = app_sub.add_parser("status", help="只读检查 App 登录态与账号状态")
    status.set_defaults(handler=cmd_status)

    login = app_sub.add_parser(
        "login", help="按原生 App 抓包流程发送短信验证码并登录（交互，会发真实短信）"
    )
    login.set_defaults(handler=cmd_login)

    tickets = app_sub.add_parser("tickets", help="只读列出活动票档、余票与开售时间")
    tickets.add_argument(
        "--event", type=int, default=7454, help="活动 ID（默认 7454 = COMICUP 33）"
    )
    tickets.set_defaults(handler=cmd_tickets)

    buyers = app_sub.add_parser("purchasers", help="只读列出常用购票人（仅在本机终端显示）")
    buyers.set_defaults(handler=cmd_purchasers)
    buyers_alias = app_sub.add_parser("buyers", help="purchasers 的别名：列出并选择实名购票人")
    buyers_alias.set_defaults(handler=cmd_purchasers)

    prepare = app_sub.add_parser("prepare", help="选择票档/数量/实名购票人/时间并保存配置")
    prepare.add_argument("--event", type=int, default=7454, help="活动 ID（默认 7454）")
    prepare.add_argument("--ticket", type=int, help="票档 ID；省略时交互选择")
    prepare.add_argument("--count", type=int, help="购票数量；省略时交互选择")
    prepare.add_argument("--buyer-id", help="实名购票人 ID，多个用英文/中文逗号分隔")
    prepare.add_argument("--start", help="北京时间，如 2026-12-24 20:00:00；now 表示不指定手动时间")
    prepare.add_argument(
        "--mode", choices=["submit", "stock"], help="submit=到点直接提交；stock=先查余票"
    )
    prepare.add_argument("--interval-ms", type=int, help="重试/轮询间隔毫秒（250–5000）")
    prepare.add_argument("--duration-minutes", type=int, help="最长运行分钟（1–120）")
    prepare.add_argument(
        "--warmup-seconds",
        type=int,
        help=f"开售前多少秒复检票档/开售时间，0=关闭（默认 {DEFAULT_WARMUP_SECONDS}）",
    )
    prepare.add_argument("--output", help="配置输出路径（默认本机数据目录 app_config.json）")
    prepare.set_defaults(handler=cmd_prepare)

    preflight = app_sub.add_parser(
        "preflight", help="只读检查配置、票档、实名人和购票人资格（不下单）"
    )
    preflight.add_argument("--config", help="App 配置路径（默认本机数据目录 app_config.json）")
    preflight.set_defaults(handler=cmd_preflight)

    run = app_sub.add_parser("run", help="运行 App 原生抢票；不加 --live 只演练，不会提交订单")
    run.add_argument("--config", help="App 配置路径（默认本机数据目录 app_config.json）")
    run.add_argument(
        "--live", action="store_true", help="确认真实提交订单（可能占用额度，请核对后再加）"
    )
    run.set_defaults(handler=cmd_run)

    notify = app_sub.add_parser(
        "notify",
        help="配置/测试通知：默认开启本机通知，可选 Bark、Server酱、PushPlus、ntfy、Telegram",
    )
    notify_sub = notify.add_subparsers(dest="notify_command", required=True)
    notify_status = notify_sub.add_parser("status", help="查看通知渠道与事件（不显示 token）")
    notify_status.set_defaults(handler=cmd_notify_status)
    notify_set = notify_sub.add_parser("set", help="保存通知配置（token 等只写入本机私有文件）")
    notify_set.set_defaults(local=None, sound=None)
    local_group = notify_set.add_mutually_exclusive_group()
    local_group.add_argument(
        "--local", dest="local", action="store_true", default=None, help="开启本机通知"
    )
    local_group.add_argument(
        "--no-local", dest="local", action="store_false", default=None, help="关闭本机通知"
    )
    sound_group = notify_set.add_mutually_exclusive_group()
    sound_group.add_argument(
        "--sound", dest="sound", action="store_true", default=None, help="本机通知带提示音"
    )
    sound_group.add_argument(
        "--no-sound", dest="sound", action="store_false", default=None, help="本机通知静音"
    )
    notify_set.add_argument(
        "--bark-token", help="Bark key，或自建 Bark 完整 http(s) 地址；空字符串清除"
    )
    notify_set.add_argument("--serverchan-key", help="Server酱 Turbo SendKey；空字符串清除")
    notify_set.add_argument("--pushplus-token", help="PushPlus token；空字符串清除")
    notify_set.add_argument(
        "--ntfy-url", help="ntfy topic URL，例如 https://ntfy.sh/your-topic；空字符串清除"
    )
    notify_set.add_argument("--ntfy-username", help="ntfy Basic 用户名（可选）")
    notify_set.add_argument("--ntfy-password", help="ntfy Basic 密码（可选）")
    notify_set.add_argument("--telegram-bot-token", help="Telegram Bot token；空字符串清除")
    notify_set.add_argument("--telegram-chat-id", help="Telegram chat_id；空字符串清除")
    notify_set.add_argument(
        "--telegram-http-proxy", help="Telegram 代理，例如 http://127.0.0.1:8080"
    )
    notify_set.add_argument(
        "--events",
        help="触发事件，逗号分隔：success,uncertain,blocked,failed,stopped（默认 success,uncertain,blocked）",
    )
    notify_set.add_argument("--retries", type=int, help="每个远程渠道最多尝试次数（1–10）")
    notify_set.add_argument("--backoff-seconds", type=float, help="通知失败初次指数退避秒数")
    notify_set.add_argument(
        "--clear-remote", action="store_true", help="清除全部远程渠道 token/URL"
    )
    notify_set.set_defaults(handler=cmd_notify_set)
    notify_test = notify_sub.add_parser("test", help="发送一条测试通知（不代表抢票结果）")
    notify_test.set_defaults(handler=cmd_notify_test)
    return app


def run_app_command(args: argparse.Namespace) -> int:
    handler = getattr(args, "handler", None)
    if not callable(handler):
        _print_error("缺少 app 子命令，请运行 `./cpp-app --help`")
        return 2
    return int(handler(args))


__all__ = [
    "APP_CONFIG_SCHEMA",
    "add_app_parser",
    "build_app_config_payload",
    "load_app_config",
    "run_app_command",
]
