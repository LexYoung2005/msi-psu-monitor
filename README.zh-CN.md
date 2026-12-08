# MSI 电源监控 · Linux

面向 **MSI MPG Ai1300TS PCIE5** 的 GTK 原生桌面监控工具，界面参考 MSI Center。

## 功能

- 实时总输出功率、效率、内部温度、风扇转速。
- 两个 GPU 供电接口的 12 路引脚电流；在各接口上方分别显示功耗估算。
- 三路输出电流、实时功率曲线、近 7 天用电量与 24 小时历史。
- GNOME 顶栏显示实时功率，关闭窗口后仍在后台运行。
- 应用列表入口、登录后自启、自动重连和 1 / 2 / 5 秒刷新。
- 仅读取遥测，不修改风扇模式、过流保护或固件。

已在 Ubuntu 22.04 / GNOME 42 X11 / Python 3.10 上实机验证。
目前只支持 USB VID:PID 为 `0db0:aa6f` 的 Ai1300TS，不宣称支持 Ai1600TS。

## 安装

### .deb 安装（推荐）

从 [Releases](https://github.com/LexYoung2005/msi-psu-monitor/releases/latest) 下载
`msi-psu-monitor_1.1.0_all.deb` 和 `SHA256SUMS`：

```bash
sha256sum --ignore-missing -c SHA256SUMS
sudo apt install ./msi-psu-monitor_1.1.0_all.deb
msi-psu-monitor
```

安装包已包含应用入口、登录后后台自启和这台电源专用的 udev 访问规则，无需另外运行权限安装器。
包的架构为 `all`，程序使用 Python；桌面环境仍以 Ubuntu/GNOME 为已验证目标。
卸载使用 `sudo apt remove msi-psu-monitor`，用户历史数据会保留。

已有源码版用户：先关闭旧版自启并退出，再将用户目录中的旧应用入口
`~/.local/share/applications/io.local.MsiPsuMonitor.desktop` 和旧自启项
`~/.config/autostart/msi-psu-monitor.desktop` 改名备份，避免覆盖系统安装包的入口。

### 从源码安装

```bash
sudo apt install python3 python3-gi python3-gi-cairo python3-cairo \
  gir1.2-gtk-3.0 libayatana-appindicator3-1 desktop-file-utils gnome-terminal
git clone https://github.com/LexYoung2005/msi-psu-monitor.git
cd msi-psu-monitor
python3 install_monitor.py
sudo python3 install_device_access.py --uid "$(id -u)"
```

主安装器使用普通桌面用户运行，**不要加 sudo**。
它会安装到 `~/.local/share/msi-psu-monitor/app/`，添加“MSI 电源监控”应用入口并启用登录后后台自启。
独立权限安装器只为指定用户授权 `0db0:aa6f` 这台 USB 电源，避免每次重启都要重新 setfacl。
GNOME 需要启用 AppIndicator 扩展，Ubuntu 默认桌面已提供。

从应用列表打开 **MSI 电源监控**。关闭窗口只会隐藏；点击顶栏功率可以重新打开或退出。
自启与刷新间隔在“应用设置”中调整。

## 两个接口的功耗

每个接口的功耗按 **该接口 6 路实测电流之和 × 标称 12V** 计算，显示 `≈` 和“功耗估算”。
目前没有独立验证接口电压，因此不能将它表述为硬件直接返回的功率读数。
总输出功率直接读取电源报告；两接口之外还有 CPU、主板及其他负载，所以两者不需要相加等于总功率。

能耗从安装后开始，通过连续有效的直流输出功率积分得到，不是墙插耗电量或电源寿命累计值。
断连期间不估算。每日能耗目前按北京时间分桶。

## 命令行与测试

```bash
python3 read_msi_psu.py --check
python3 read_msi_psu.py
python3 -m unittest discover -v
```

独立读取脚本只需要 Python 标准库。协议含 `FA 51` 身份握手，再查询 `51 E0` / `51 30` / `51 40`。
完整说明见 [README](README.md) 和 [协议记录](docs/PROTOCOL.md)。

构建 `.deb`、源码压缩包和校验值：

```bash
python3 scripts/build_deb.py
```

输出在 `dist/`，只需 Python 与 `dpkg-deb`，构建时不需要 root 权限。

## 开源说明

采用 [MIT 许可证](LICENSE)。这是独立项目，不是 MSI 官方软件。
协议研究参考 [RTXLens](https://github.com/Codeh4ck/RTXLens) 和
[LibreHardwareMonitor #2647](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/issues/2647)。
仓库不包含开发机器的路径、日志、遥测数据库，也不打包第三方源码和抓包。
