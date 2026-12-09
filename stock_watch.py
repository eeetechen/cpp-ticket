"""回流票状态监控器（独立脚本，不影响 biliTickerBuy 主程序）。

匿名轮询 B 站会员购公开详情接口，盯指定票档的售卖状态字段：
  sale_flag_number: 4=售罄 8=暂时售罄 6=库存紧张(有票) 1=不可售 ...
  clickable: True 表示按钮可点击（可购买）

当状态从「售罄类」变化为「有票类」时：
  1. 终端大声告警
  2. 可选：Server酱推送到微信
  3. 可选：自动拉起 biliTickerBuy 抢票任务（--config-file 指定配置）

本脚本不登录、不携带任何 cookies，全部请求匿名发出，与账号零关联。
零风险轮询：建议 --interval 30~60 秒。

用法示例：
  # 只监控告警
  python stock_watch.py --project-id 1007551 --sku-id 968947

  # 监控 + 有票自动拉起抢票任务
  python stock_watch.py --project-id 1007551 --sku-id 968947 \
      --config-file "配置文件路径.json" \
      --serverchan-key SCTxxxx
"""

from __future__ import annotations

import argparse
import random
import subprocess
import sys
import time
from datetime import datetime

import requests

NEW_DETAIL_URL = "https://mall.bilibili.com/mall-search-items/items_detail/info"
GETV2_URL = "https://show.bilibili.com/api/ticket/project/getV2"
HEADERS = {
    "user-agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "referer": "https://show.bilibili.com/",
}

SALES_FLAG_MAP = {
    1: "不可售",
    2: "预售",
    3: "停售",
    4: "售罄",
    5: "不可用",
    6: "库存紧张",
    8: "暂时售罄",
    9: "不在白名单",
    101: "未开始",
    102: "已结束",
    103: "未完成",
    105: "下架",
    106: "已取消",
}

SOLD_OUT_FLAGS = {4, 8, 1}  # 售罄 / 暂时售罄 / 不可售：视为「无票」基线状态
HAS_STOCK_FLAGS = {6}  # 库存紧张：热门项目的「有票」标志


def fetch_detail(project_id: int) -> dict:
    """匿名 GET 老接口 getV2（不带任何 cookies）。失败抛异常。"""
    resp = requests.get(
        GETV2_URL,
        params={"id": project_id, "project_id": project_id},
        headers=HEADERS,
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json().get("data", {})


def iter_tickets(data: dict):
    """遍历 payload 中所有 (screen, ticket)。"""
    for screen in data.get("screen_list", []) or []:
        for ticket in screen.get("ticket_list", []) or []:
            yield screen, ticket


def sku_status(ticket: dict) -> tuple[int, bool, str]:
    """返回 (sale_flag_number, clickable, 状态文字)。"""
    flag = ticket.get("sale_flag_number", ticket.get("saleFlagNumber"))
    clickable = bool(ticket.get("clickable"))
    text = SALES_FLAG_MAP.get(flag, "可购买" if clickable else "未知状态")
    return flag, clickable, text


def is_available(flag: int, clickable: bool) -> bool:
    """判定当前是否处于「有票」状态。"""
    return flag in HAS_STOCK_FLAGS or clickable


def send_serverchan(key: str, title: str, message: str) -> None:
    try:
        requests.post(
            f"https://sctapi.ftqq.com/{key}.send",
            data={"title": title, "desp": message},
            timeout=10,
        )
        print(f"[推送] Server酱已发送: {title}")
    except Exception as exc:
        print(f"[推送] Server酱发送失败: {exc}")


def launch_buy(python_exe: str, config_file: str, interval_ms: int) -> subprocess.Popen:
    """拉起 biliTickerBuy 抢票任务（带登录态）。"""
    print(f"[抢票] 自动拉起任务: {config_file}")
    return subprocess.Popen(
        [
            python_exe,
            "main.py",
            "buy",
            "--config-file",
            config_file,
            "--interval",
            str(interval_ms),
        ],
        cwd=__import__("os").path.dirname(__import__("os").path.abspath(__file__)),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="B站回流票匿名状态监控")
    parser.add_argument("--project-id", type=int, required=True)
    parser.add_argument(
        "--sku-id", default="0", help="只盯这些票档,逗号分隔;0=监控全部票档"
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=3.0,
        help="轮询间隔秒数(默认3,匿名请求不吃账号额度,可放心调低)",
    )
    parser.add_argument(
        "--config-file", default="", help="有票时自动拉起的抢票配置JSON路径"
    )
    parser.add_argument(
        "--sku-config",
        default="",
        help="冲突组模式:sku:配置路径 映射,逗号分隔(如 960169:a.json,960028:b.json)。"
        "同组任何 sku 出票只拉起其对应配置一次,组内其余成员自动锁定",
    )
    parser.add_argument("--serverchan-key", default="", help="Server酱 Turbo SendKey")
    parser.add_argument(
        "--launch-interval", type=int, default=3000, help="拉起任务时的抢票间隔毫秒"
    )
    parser.add_argument(
        "--once-if-launched", action="store_true", help="拉起抢票后退出监控"
    )
    args = parser.parse_args()

    python_exe = sys.executable
    launched = False
    launched_locks: set = set()  # 冲突组模式下按场次锁定
    prev_status: dict[int, str] = {}
    consecutive_errors = 0

    # 冲突组模式:解析 sku→配置 映射;组内任何成员出票只拉起一次(同天限购保护)
    sku_config_map: dict[int, str] = {}
    if args.sku_config:
        for pair in args.sku_config.split(","):
            sku_str, _, path = pair.partition(":")
            sku_str = sku_str.strip()
            if sku_str and path.strip():
                sku_config_map[int(sku_str)] = path.strip()
        if sku_config_map:
            print(f"[冲突组模式] 监控 {len(sku_config_map)} 个票档,组内只拉起一次:")
            for sid, path in sku_config_map.items():
                print(f"    sku {sid} → {path}")

    def resolve_config(sku_id: int) -> str:
        if sku_config_map:
            return sku_config_map.get(sku_id, "")
        return args.config_file

    print(
        f"开始监控项目 {args.project_id}"
        + (f" / sku {args.sku_id}" if args.sku_id != "0" else " / 全部票档")
        + f" | 轮询间隔 {args.interval}s | 匿名模式(无cookies)"
    )

    while True:
        now = datetime.now().strftime("%H:%M:%S")
        try:
            data = fetch_detail(args.project_id)
            consecutive_errors = 0
        except requests.HTTPError as exc:
            # 429/5xx：匿名请求的 IP 级限速。指数退避，恢复后自动回到正常节奏。
            consecutive_errors += 1
            backoff = min(2.0 * (2**consecutive_errors), 120)
            print(
                f"[{now}] HTTP {exc.response.status_code if exc.response else '?'} 限流/异常，退避 {backoff:.0f}s"
            )
            time.sleep(backoff)
            continue
        except Exception as exc:
            consecutive_errors += 1
            backoff = min(2.0 * (2**consecutive_errors), 300)
            print(f"[{now}] 拉取失败({exc})，{backoff:.0f}s 后重试")
            time.sleep(backoff)
            continue

        for screen, ticket in iter_tickets(data):
            sku_id = ticket.get("id")
            in_watch_list = args.sku_id != "0" and sku_id in {
                int(x) for x in args.sku_id.split(",") if x.strip()
            }
            in_config_map = sku_id in sku_config_map
            if args.sku_id != "0" and not in_watch_list and not in_config_map:
                continue
            if sku_config_map and not in_config_map:
                continue
            flag, clickable, text = sku_status(ticket)
            desc = ticket.get("desc", "")
            price = ticket.get("price", 0) / 100
            available = is_available(flag, clickable)
            prev = prev_status.get(sku_id)
            prev_available = None if prev is None else prev[1]

            if prev is not None and prev[0] != text:
                marker = "🎫 有票!" if available else ""
                print(
                    f"[{now}] sku {sku_id} 「{desc}」 ¥{price} "
                    f"状态: {prev[0]} → {text} {marker}"
                )

            if available and prev_available is False:
                title = f"回流票出现! {desc} ¥{price}"
                message = f"sku {sku_id} 状态从「{prev[0]}」变为「{text}」"
                print(f"\a\a\a[{now}] {title} {message}")
                # 冲突组模式:优先用触发 sku 自己的配置;锁定的单位是「场次」
                # (同场次的多个票档互斥只拉起一次,不同场次互不影响)
                lock_key = screen.get("id")
                target_config = (
                    sku_config_map.get(sku_id, "")
                    if sku_config_map
                    else args.config_file
                )
                already = lock_key in launched_locks if sku_config_map else launched
                # 顺序:先拉起抢票任务(分秒必争),再发通知
                if target_config and not already:
                    launch_buy(python_exe, target_config, args.launch_interval)
                    if sku_config_map:
                        launched_locks.add(lock_key)
                        print(
                            f"[冲突组] 场次 {lock_key} 已拉起抢票任务,"
                            "该场次其余票档锁定;其他场次继续监控"
                        )
                    else:
                        launched = True
                    if args.serverchan_key:
                        send_serverchan(args.serverchan_key, title, message)
                    if args.once_if_launched:
                        print("已拉起抢票任务，监控退出。")
                        return
                elif args.serverchan_key and not target_config:
                    send_serverchan(args.serverchan_key, title, message)

            prev_status[sku_id] = (text, available)

        # 秒级轮询 + 随机抖动：匿名请求不吃账号额度，可以放心拉高频率；
        # 抖动避免固定周期形成规律性流量特征。
        time.sleep(args.interval + random.uniform(0, args.interval * 0.3))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n监控已手动停止。")
