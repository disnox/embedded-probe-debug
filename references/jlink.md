# SEGGER J-Link

适用于工程已配置 SEGGER 探针的快照、下载校验和 RTT 采集。记录实际使用的 J-Link 软件版本。同一主机装有多版时，沿用项目或历史成功记录中的可执行文件，先核对设备定义和脚本兼容性。

## Commander 批处理

Windows 使用 `JLink.exe`。其他系统通常使用 `JLinkExe`。可按项目配置构造批处理入口，下面是待用项目实值替换且经审阅的参数形态。

```powershell
& '<J-Link 可执行文件>' -USB '<探针序列号>' -Device '<SEGGER 设备名>' -If '<SWD 或 JTAG>' `
    -Speed '<kHz>' -AutoConnect 0 -ExitOnError 1 -CommandFile '<已审阅脚本路径>'
```

- `-USB` 用于固定探针身份，版本支持条件以 SEGGER 文档为准。确认 `-Device` 使用的是项目所需的 SEGGER 设备名，必要时核对项目设备定义和 Flash 加载器。
- `-AutoConnect 0` 让脚本明确安排连接时机。逐条检查 `connect`、`reset`、`halt`、下载、`go` 和退出行为，以及设备初始化脚本。对运行中的 MCU 使用 `Mem32` 或 `SaveBin` 前，先确认该目标和配置支持所需的背景读取行为。
- 按项目成熟脚本选择 `LoadFile` 或 `LoadBin`。BIN 的装载地址取自镜像布局。分别记录下载和校验范围。`VerifyBin` 直接回读可访问地址并比对，外部 Flash 还需确认当前接口初始化状态。检查进程退出码和逐步日志，发现脚本改写退出策略或设备状态时保留原始证据。
- 失败、超时或退出后按实际状态决定后续操作。工作 RAM、缓存设置、复位策略和 Flash 地址使用该板的配置。

## RTT

目标已有 RTT 时，核对控制块来源、通道号和数据格式。使用匹配的固件和工具，优先复用拥有该探针的现有会话。独立启动 `JLinkRTTLogger` 前核对其连接方式、对目标状态的影响和现有会话归属。保留原始流或导出文件，记录起止时间、通道与缺失样本。

详见 [J-Link Commander](https://kb.segger.com/J-Link_Commander)、[J-Link RTT Logger](https://kb.segger.com/J-Link_RTT_Logger)。
