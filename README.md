# daozai-lighthouse-traffic

岛仔（Daozai）插件 + 本地守护进程：在灵动岛上实时显示灯塔（BeaconLink）已用/剩余流量，并在异常耗流时用 4 小时红灯与原生弹窗点名 Top 耗流进程。

## 功能

- **灵动岛常驻**：红色已用 `/` 绿色剩余（纯数字），最右侧滚动 4 小时状态点（双向合计 > 200 MB 变红）。
- **展开卡片**：总量概览 + 近 4h / 今日用量 + 按近 4h 降序的 Top 5 耗流进程（分列 `↑上传` / `↓下载` 并附今日累计）+ 同步时间与采集器状态。
- **两层账本**：流动 4 小时（分钟级滑窗）与固定自然日（本机 00:00 清零）；存于 `%LOCALAPPDATA%\daozai-lighthouse-traffic\`，重启不丢。
- **当日超 1 GB** 首次触发一条 `plugin-notices` 原生通知（点名 Top 3），当日不重复刷屏。
- **0 流量演练**：不消耗真实流量即可验证 4h 红灯与今日弹窗，并可一键恢复真实账本。

## 架构（三层，与 ippure / mijia 解耦）

1. **Go 单文件 ETW 采集器**（`collector/`）：订阅 `Microsoft-Windows-Kernel-Network`，按灯塔 include 白名单聚合每进程上传/下载字节，监听 `127.0.0.1:18768`（`/usage`、`/shutdown`）。通过一次性 UAC 注册的登录计划任务以最高权限无窗常驻。
2. **Python 3.10+ 纯标准库无窗守护进程**（`src/lighthouse_traffic/`）：监听 `127.0.0.1:18767`。只读灯塔 `shared_preferences.json` 取用量真值（仅 6 个白名单字段）并同步 include 进程白名单，维护两层账本，输出快照与演练接口。
3. **岛仔 QuickJS 只读插件**（`plugin/`，ID `yuki.lighthouse-traffic`）：`island.pinned` 画布 + `status.page`，`refreshSeconds: 60`。

口径：流量总量 = 上传 + 下载双向合计；仅支持 `include` 代理模式；强制排除 `dengta.exe`、`NekoHelper.exe`、采集器自身与回环地址，严格防双计。

## 目录结构

```
collector/               Go ETW 采集器（单文件）
src/lighthouse_traffic/  Python 守护进程（纯标准库）
plugin/                  岛仔插件（plugin.json / main.js / cover.png）
scripts/                 run_daemon.py、start_daemon.pyw、drill.py、install_plugin.py、install_etw_task.ps1
tests/                   pytest + 插件 JS 测试
SPEC.md                  设计规范与验收标准
```

## 环境要求

- Windows 10 / 11
- Python 3.10+（守护进程仅用标准库；测试需 pytest）
- Go 1.22+（仅用于构建采集器）
- 已登录灯塔客户端，且使用按进程 `include` 代理模式

## 安装

### 1. 构建并安装 ETW 采集器（一次性，需管理员）

```powershell
cd collector
go build -trimpath -ldflags "-H=windowsgui -s -w" -o ..\dist\lighthouse-etw-collector.exe .
cd ..
# 在「已提权」的 PowerShell 中运行：
powershell -ExecutionPolicy Bypass -File scripts\install_etw_task.ps1
```

注册登录计划任务 `DaozaiLighthouseETW`（最高权限、无窗）。验证：

```powershell
Invoke-RestMethod http://127.0.0.1:18768/usage
```

### 2. 启动 Python 守护进程

```powershell
python scripts\run_daemon.py        # 前台运行，便于看日志
pythonw scripts\start_daemon.pyw    # 无窗后台，日志见 %LOCALAPPDATA%\daozai-lighthouse-traffic\daemon.log
```

### 3. 安装岛仔插件

```powershell
python scripts\install_plugin.py
```

随后在岛仔「设置 → 插件 → 开发者工具」导入 `plugin.json`，并在「已安装 → 授权数据源」填入 `http://127.0.0.1:18767/api/daozai/lighthouse/snapshot`。启用原生通知：在「设置 → 消息提醒 → 本机通知来源」填写来源 ID `yuki.lighthouse-traffic`。

## 配置

首次运行自动生成 `%LOCALAPPDATA%\daozai-lighthouse-traffic\config.json`：

```json
{ "rolling_4h_mb": 200.0, "daily_alert_gb": 1.0, "port": 18767 }
```

## 0 流量演练（不消耗真实流量）

守护进程运行时执行：

```powershell
python scripts\drill.py 4h 210MB    # 4h 窗口 > 200MB，灵动岛状态点变红
python scripts\drill.py day 1.05GB  # 今日 > 1GB，触发原生通知（点名 Top 3）
python scripts\drill.py clear       # 清空演练，恢复真实账本
```

## 接口

- `GET  http://127.0.0.1:18767/api/daozai/lighthouse/snapshot`（别名 `/api/daozai/snapshot`）
- `POST http://127.0.0.1:18767/api/daozai/lighthouse/drill`（演练用）
- 采集器：`GET /usage`、`POST /shutdown`（`127.0.0.1:18768`）

## 隐私与安全

- 守护进程仅监听 `127.0.0.1`。
- 只读灯塔偏好文件，且仅读取 6 个用量/配额字段与 include 白名单；不读取、不记录、不外传设备 ID、后端地址、Token、Cookie、订阅链接或真实住宅 IP。
- 不安装 Npcap / WinDivert 等驱动，不装自签 CA，不修改灯塔配置或代理端口。
- 排除 `dengta.exe`、`NekoHelper.exe`、采集器自身与回环地址，严格防双计。

## 测试

```powershell
pip install -e ".[dev]"
python -m pytest -v
node tests\test_plugin.js
```

## 许可证

MIT，详见 [LICENSE](LICENSE)。
