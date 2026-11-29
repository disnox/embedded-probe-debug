# RTT、J-Scope、SystemView 与跟踪

| 观测问题 | 工具 | 启动条件 |
| --- | --- | --- |
| 看启动或故障日志 | J-Link RTT Viewer/Logger | 固件已有 RTT。核对控制块、通道和格式。 |
| 看给定、反馈或中间变量的趋势 | J-Scope | HSS 需要目标支持后台内存读及匹配 ELF。RTT 模式需要相应固件插桩。 |
| 查中断服务耗时、任务抢占或调度抖动 | SystemView | 固件带相应事件与时钟配置。按目标支持选择连续、单次或事后记录。 |
| 读 ITM 输出 | J-Link SWO Viewer | 芯片、探针、板卡连线和固件配置支持 SWO。核对 CPU 时钟、SWO 速率和 ITM 端口。 |
| 看指令路径、覆盖率或指令级性能 | Ozone 与对应追踪硬件 | 按探针、目标和布线核对可用 trace 源以及工具许可。 |

## RTT 日志

从匹配 ELF 或工程配置核对 RTT 控制块与通道。先确认目标已初始化控制块。自动搜索失败时，使用已核对的 RAM 地址或搜索范围。文本和二进制通道按原格式保存，附协议版本或字段说明。同一 RTT 缓冲区只使用一个消费者，已有调试器连接时用工具支持的复用方式。记录缓冲区满时的策略和数据缺口。实时控制任务内要核对 RTT 写入是否会阻塞。 [RTT 文档](https://kb.segger.com/RTT) · [RTT Logger](https://kb.segger.com/J-Link_RTT_Logger)

## J-Scope 变量采样

先从匹配 ELF 挑少量可观测符号，例如给定和反馈，核对类型、单位、缩放和地址。HSS 适合能后台读内存的目标，先用短窗口确认采样间隔和变量刷新节奏。需要多变量按同一控制周期取样时，使用固件打包的 RTT 记录并核对记录时间戳。导出 CSV，保留原始文件、实际采样率、丢样和运行工况。 [J-Scope 手册](https://kb.segger.com/J-Scope)

## 中断与追踪

测控制 ISR 时先确认 SystemView 已记录 ISR 进入/退出或在明确的控制区间打点。核对时间戳频率和事件溢出，记录固件版本、插桩配置和负载，使用条件可比的测量窗口。至少保留窗口、样本数、典型值和最大观察值，报告插桩开销和未覆盖工况。SWO 适用于已配置的 ITM 流。指令轨迹与覆盖率按 Ozone 的探针支持表核对，记录实际硬件、trace 源与捕获范围。 [SystemView](https://www.segger.com/products/development-tools/systemview/) · [J-Link SWO Viewer](https://kb.segger.com/J-Link_SWO_Viewer) · [Ozone](https://www.segger.com/products/development-tools/ozone-j-link-debugger/)
