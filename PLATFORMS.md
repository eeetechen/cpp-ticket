# 平台运行与打包说明

## macOS

### 下载版

1. 下载 `xiaomang-ticket-macos-arm64.zip`（Apple Silicon）或 `xiaomang-ticket-macos-x64.zip`（Intel）。
2. 解压得到 `XiaomangTicket.app` 和说明文件，把应用拖到“应用程序”目录。
3. 首次打开如果提示“无法验证开发者”，请在 Finder 中右键应用 → “打开”，或到
   “系统设置 → 隐私与安全性”中点击“仍要打开”。
4. 如果仍被隔离，可在终端执行：

   ```bash
   xattr -dr com.apple.quarantine /Applications/XiaomangTicket.app
   ```

应用会启动本地 Gradio 服务并打开默认浏览器。默认地址为 `http://127.0.0.1:17870`。

指定端口或禁用自动打开浏览器时，可从终端启动：

```bash
/Applications/XiaomangTicket.app/Contents/MacOS/XiaomangTicket ui --port 17871 --no-browser
```

### 源码运行

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e .
.venv/bin/python main.py ui
```

## Windows

### 下载版

1. 下载并解压 `xiaomang-ticket-windows-x64.zip`。
2. 双击 `XiaomangTicket.exe`。首次启动可能会弹出 SmartScreen 提示，选择“更多信息 → 仍要运行”。
3. 程序会启动本地服务并打开默认浏览器（`http://127.0.0.1:17870`）。

当前打包保留控制台窗口，便于看到启动错误和日志；关闭控制台窗口会退出程序。

要指定端口，可在 PowerShell 中运行：

```powershell
.\XiaomangTicket.exe ui --port 17871 --no-browser
```

### 源码运行

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\python.exe main.py ui
```

## 数据目录与隐私

默认数据目录：

- macOS / Linux：`~/.xiaomang-ticket`
- Windows：`C:\Users\<用户名>\.xiaomang-ticket`

其中保存：

- `credentials.json`：登录 ticket/uuid、本机设备 ID 和页面 cookie（文件权限在 POSIX 上为 600）；
- `settings.json`：上次使用商品 ID、开售时间、重试间隔等界面设置；
- `logs/app.log`：本地运行日志；
- `payment_qr/`：下单成功后的支付二维码图片；
- `exports/`：导出的演出/票档抢票配置（JSON，可用「导入配置」恢复），
  以及导出的登录态文件 `xmt-login-*.json`（**含 ticket/uuid，等同账号密码**，
  权限 600，仅限本人可信设备迁移，用完请删除）。

设置环境变量 `XMT_DATA_DIR` 可指定其他数据目录。若用户主目录不可写，程序会依次退回到
项目/可执行文件旁的 `xmt_data` 或系统临时目录；当前实际路径显示在界面“使用说明”中。

**注意：`credentials.json` 中含有可登录你小芒账号的 ticket，请勿分享、上传或提交到 Git。**
本项目的 `.gitignore` 已忽略本地数据目录和 cookie/凭据文件。

## 本地构建

需要 Python 3.11+ 与 [PyInstaller](https://pyinstaller.org/)。

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip install "pyinstaller~=6.20.0"
.venv/bin/pyinstaller main.spec
```

macOS 产物在 `dist/XiaomangTicket.app`；Windows 产物在 `dist\XiaomangTicket.exe`。构建产物未做
code signing/notarization；对外分发需要自行配置证书并遵守本仓库许可证。

GitHub Actions 会自动构建三平台：

- `macos-14` → `xiaomang-ticket-macos-arm64.zip`
- `macos-15-intel` → `xiaomang-ticket-macos-x64.zip`
- `windows-latest` → `xiaomang-ticket-windows-x64.zip`

## 常见问题

**浏览器没有自动打开？** 手动打开 `http://127.0.0.1:17870`；如果改过端口，使用对应端口。

**端口被占用？** 使用 `ui --port 17871` 指定其他端口。

**macOS 提示“应用已损坏”？** 通常是 Gatekeeper 隔离属性，执行上面的 `xattr` 命令；
仍然失败时请确认下载的压缩包未被截断。

**Windows 杀毒软件拦截？** PyInstaller 单文件程序容易被误报，确认来源后可选择允许。

**登录触发滑块验证？** 在浏览器登录小芒网页版后导入登录态；当前版本不绕过验证码。
