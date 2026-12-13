---
name: embedded-probe-debug
description: 使用 SEGGER J-Link 调试嵌入式目标。适用于探针连接排查、固件烧录与校验、GDB/Ozone 源码调试、ELF/AXF 与 HardFault 分析、RTT 日志、J-Scope 变量采样、SystemView/SWO 跟踪、离线波形绘制及台架取证。
---

# 嵌入式探针调试

## 先锁定任务和目标

1. **明确操作范围。** ELF/AXF 符号解析、已有日志和波形分析、脚本审阅可离线完成。连接实板前确认本次授权的板卡和操作，说明读写范围以及连接和退出是否会暂停、复位或恢复运行。
2. **核对工程配置。** 从工程和台架资料确认板卡版本、完整 MCU 型号和目标内核、SEGGER 设备名、探针序列号、SWD/JTAG 接口及速率。按项目已验证的配置选择 J-Link 工具版本和连接方式。涉及地址时核对内存图和链接布局，解析符号时使用与板上固件匹配的 ELF/AXF。
3. **确认 J-Link 可用。** 先核对探针身份、目标支持和会话占用情况。同一目标由一个调试会话管理，已有调试器或采集流时先确认是否支持复用。缺少匹配的探针、目标定义或可核验配置时，先交付离线结果并列出待确认项。

| 当前任务或工具 | 只加载对应参考 |
| --- | --- |
| 新数据源、分析方法、长期记录、观测与变更边界 | [调试扩展指南](references/extensions.md) |
| 向其他 Skill 交付本轮观测 | [公共交接约定](references/interop.md) |
| J-Link 识别、连接排查、下载校验、内存快照 | [Commander 与连接诊断](references/jlink.md) |
| 断点、单步、变量观察与修改、ELF/AXF 地址定位、HardFault | [GDB、Ozone 与故障现场](references/jlink-debug.md) |
| 日志、运行中变量采样、ISR/RTOS 时序、SWO 或指令跟踪 | [J-Link 采集与跟踪](references/jlink-capture.md) |
| 规划全程采集、核对覆盖、切换点图与线图 | [波形采集与出图设计](references/waveform-visualization.md) |
| J-Flash 批量烧录、Flasher 脱机烧录、远程探针 | [量产烧录与远程调试](references/jlink-operations.md) |

## 观察、烧录和采集

- **观察**。优先读取已经确认可观测的固件变量或安全寄存器。查清寄存器是否读清除、是否弹出 FIFO。运行中读取须确认 J-Link、目标和连接配置支持所需的运行状态。快照记录读宽、地址或符号、时刻和目标状态。
- **烧录**。确认本次授权烧录且目标可安全操作，再核对镜像类型与摘要、写入和校验范围、擦除策略及退出后的目标状态。按工程规则保护 Bootloader、参数区、校准区和 NVS。审阅 J-Link 脚本和设备初始化动作，校验结论以实际覆盖范围为准。
- **采集**。按[采集计划](references/waveform-visualization.md#采集计划与覆盖检查)确定基线、运行各阶段及停止后的目标窗口和时间分辨率。优先保存全程原始记录，登记时间基准、通道、缺样和采集开销。运行与故障状态由项目指定的状态源确认。
- **台架操作**。影响目标运行的操作由项目授权的入口执行。动手前确认当前台架的运行范围和独立停机手段，分清脚本的采集阈值、台架的物理限制和固件保护。复位后重新确认状态。操作超时或断链时先保全日志并核对目标状态。

**离线波形**。用[覆盖检查脚本](scripts/waveform_capture.py)核对目标窗口、必要通道和采样间隔。用[绘图脚本](scripts/plot_waveforms.py)按 [Style B](references/waveform-visualization.md#style-b-版式) 生成点图、线图或阶梯图，每张图一并交付同名 PNG、SVG 和 CSV。全览与放大图引用同一份原始记录，覆盖与结论写在正文。

有实验目录时按[工作台证据交接](references/workbench.md)记录。汇报时分别给出离线、连接、下载校验、观测和实机行为的实际证据。
