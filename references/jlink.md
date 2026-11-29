# SEGGER J-Link

适用于工程已配置 SEGGER 探针的连接确认、下载校验和内存快照。

## 从探针到目标排查

1. 用 Commander 的 `ShowEmuList USB` 核对本机可见探针，记录实际选用的序列号和工具版本。枚举与连接目标分开操作。
2. 目标连接失败时，先查目标供电、日志里的 VTref、GND 与接口接线，再核对完整设备名、SWD/JTAG、速率和设备初始化脚本。VTref 用于判断目标电平参考。按项目允许的最小改动逐项试验，保留首个报错和每次变化。复位下连接属于目标状态变更，先确认项目支持和本次授权。
3. 连接成功但符号、变量或 Flash 数据异常时，对照工具选中的设备与访问路径、实际镜像及其链接地址。诊断记录保留工具输出、目标状态与测试过的条件。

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

## 快照与回读

已确认连接方式符合所需运行状态后，用 `Mem32` 或相应读宽检查已知地址，用 `SaveBin` 保存该任务明确指定的内存范围。按符号表、链接地址和当前固件核对范围。读取外设寄存器前核对读清除和 FIFO 等副作用。采集连续变量或事件使用对应的运行采集方式。 [J-Link Commander 手册](https://kb.segger.com/J-Link_Commander) · [运行数据采集](jlink-capture.md)
