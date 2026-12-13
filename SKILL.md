---
name: embedded-probe-debug
description: 调试嵌入式目标，从源码与 ELF/AXF 选关联变量，规划采样率、预触发、同步快照和故障补采。适用于 J-Link 连接与烧录校验、Cortex-M SWD 或 HPM6E8Y RV32 JTAG/SBA 在线采集、GDB/Ozone、HardFault、RTT、SystemView、SWO、OpenOCD、串口记录、台架取证和 Style B 波形出图。实时面板按需调用 EmberProbe 或已有的 J-Scope。已有 CSV 的测量和频谱分析优先交给 embedded-signal-analysis。
---

# 嵌入式探针调试

先确定用户要验证的现象。沿源码找到给定、反馈、状态和限制条件，用已有日志或最少的观测量区分可能原因。保留原符号、类型、单位和证据出处。把已观察到的事实、仍需验证的推断和下一项检查分开报告。

## 先锁定任务和目标

只查变量、读一次值或分析现成数据时，直接走对应路径。用户要看实时曲线时再调用[外部波形工具](references/emberprobe.md)。观测请求只覆盖观测，调参、烧录和改变运行状态分别确认。

1. **明确操作范围。** ELF/AXF 符号解析、已有日志和波形分析、脚本审阅可离线完成。连接实板前确认本次授权的板卡和操作，说明读写范围以及连接和退出是否会暂停、复位或恢复运行。
2. **核对工程配置。** 从工程和台架资料确认板卡版本、完整 MCU 型号和目标内核、SEGGER 设备名、探针序列号、SWD/JTAG 接口及速率。按项目已验证的配置选择 J-Link 工具版本和连接方式。涉及地址时核对内存图和链接布局，解析符号时使用与板上固件匹配的 ELF/AXF。
3. **确认 J-Link 可用。** 先核对探针身份、目标支持和会话占用情况。同一目标由一个调试会话管理，已有调试器或采集流时先确认是否支持复用。缺少匹配的探针、目标定义或可核验配置时，先交付离线结果并列出待确认项。

| 当前任务或工具 | 只加载对应参考 |
| --- | --- |
| 生成 C 采集钩子、检查链接内存和执行占比、追踪跨函数读写、安排补采与复测 | [采集与复测](references/recorder.md) |
| 识别构建目标、找 ARM 或 RV32 ELF、从用户描述定位源码和嵌套成员 | [工程和变量查询](references/project.md) |
| 自动选给定和反馈、计算带宽、触发前后留样、读取冻结缓冲区、依据异常补采 | [关联变量和同步采集](references/acquisition.md) |
| 按已审阅的变量表用 J-Link 限时记录到文件 | [Cortex-M SWD](references/watch.md) 或 [HPM RV32 JTAG/SBA](references/hpm.md) |
| 输出实测波形、重画历史图、把分析结果配图 | [Style B 三件套](references/waveform-visualization.md#style-b-版式)。封存的 J-Link 会话直接运行 `python -B scripts/jlink_record.py plot SESSION --out NEW` |
| 在 EmberProbe 看实时波形、复用已有曲线或导出一段历史 | [EmberProbe 按需调用](references/emberprobe.md) |
| 复用本地 OpenOCD 会话，核对调参回执 | [变量与回读](references/watch.md) |
| 串口收数、分段保存与校验 | [记录器](references/recording.md) |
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

**交付波形**。除非用户指定其他版式，实测、历史数据和分析回传的波形统一调用[绘图脚本](scripts/plot_waveforms.py)的 [Style B](references/waveform-visualization.md#style-b-版式)，不另写临时绘图代码。四路默认 2×2。异步轮询保留各路时刻，其余列留空，用点图并逐通道[核对覆盖](scripts/waveform_capture.py)。全览与放大图引用同一份原始记录。交付前打开 PNG 检查版式，核对同名 SVG 和 CSV 的时间、单位、点数。图下附 SVG 和 CSV 链接，覆盖、指标与结论写在正文。

有实验目录时按[工作台证据交接](references/workbench.md)记录。汇报时分别给出离线、连接、下载校验、观测和实机行为的实际证据。
