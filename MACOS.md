# biliTickerBuy macOS 运行说明

本项目已适配 macOS（Apple Silicon 与 Intel 均可）。以下是本机运行方法。

## 1. 环境要求

- macOS 12+
- Python ≥ 3.11（项目要求，`.python-version` 指定 3.11）。本机已验证 Python 3.12 可用：

```sh
/opt/homebrew/bin/python3.12 --version
```

## 2. 安装

```sh
cd biliTickerBuy-main
/opt/homebrew/bin/python3.12 -m venv .venv
.venv/bin/pip install -e .
```

## 3. 运行

```sh
# Web 界面（Gradio，默认浏览器打开）
.venv/bin/python main.py ui --server-name 127.0.0.1 --port 17860

# 命令行抢票
.venv/bin/python main.py buy --help
```

## 4. 本次 macOS 适配改动

1. **`util/h2client/local_sources.py`**
   原来只支持 Windows（PowerShell `Get-NetIPAddress`）发现本机网卡出口 IP。
   新增 `_discover_sources_with_ifconfig()`，在 macOS/Linux/BSD 上解析
   `ifconfig -a` 获取 en0 等网卡的 IPv4/IPv6 地址，失败时回退到 socket 方式。
   已在本机验证：正确识别 `en0` 的局域网地址。

2. **`util/__init__.py` — `get_exec_path()`**
   原逻辑用 `sys.argv[0]` 是否以 `.py` 结尾判断运行方式，macOS 上通过
   `btb` 命令或 `python -c` 运行时会误把 Python 解释器目录（`.venv/bin`、
   Homebrew 目录）当作应用目录，导致配置/日志/临时文件写入错误位置。
   现改为：非打包模式一律使用项目根目录，仅 PyInstaller 打包（frozen）时
   使用可执行文件所在目录。

3. **`util/env_sanitize.py`（新增）+ `main.py` / `tab/log.py` / `tests/conftest.py`**
   macOS 终端常见的代理环境变量 `NO_PROXY=localhost,127.0.0.1,::1,[::1]`
   会让 httpx 0.28.x 在 gradio 导入阶段抛出
   `InvalidURL: Invalid port ':1]'` 直接崩溃。
   启动最早期移除 `NO_PROXY`/`no_proxy` 中的 IPv6 条目
   （`localhost` / `127.0.0.1` 已足够覆盖本地回环）。

4. 其余平台相关代码（进程存活检测 `ctypes.windll`、`taskkill`、控制台
   关闭处理器等）上游已有 `os.name == "nt"` 分支，POSIX 分支天然支持
   macOS，无需修改。`install.sh` 与 PyInstaller 的 `main.spec` 原本就
   支持 `Darwin/arm64` 与 `Darwin/x86_64`。

## 5. 测试

```sh
.venv/bin/python -m pytest tests/ -q
```

结果：141 通过。5 个失败（`test_buy_refresh_count.py::test_default_config_values`
与 `test_local_fanout_proxy_strategy.py` 中 4 例）为上游项目自带问题，
在原始未改动代码上同样失败，与 macOS 移植无关。

## 6. 常见问题

- **`pip` 缓存目录权限告警**：`/Users/<你>/Library/Caches/pip` 属主异常时
  pip 会禁用缓存（仅影响安装速度），可执行
  `sudo chown -R $(whoami) ~/Library/Caches/pip` 修复。
- **NTP 时间同步失败不影响功能**：仅在启动时校准，同步失败会回退本地时钟。
