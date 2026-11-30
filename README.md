# 嵌入式探针调试 Skill

`embedded-probe-debug` 用于嵌入式目标的调试接入、固件烧录校验、ELF/AXF 符号定位、存储器快照和运行数据采集。它借鉴 MKLink 的调试流程，以 SEGGER J-Link 生态为主要工具链，并支持按工程配置使用 MKLink 或已有的 CMSIS-DAP/IDE 后端。

## 使用

将本仓库放入 AI 客户端的个人 Skill 目录，文件夹名为 `embedded-probe-debug`。保留 `SKILL.md`、`references/`、`scripts/` 和 `agents/` 的相对布局。按选用的探针准备厂商工具或项目工具链。 [Skill 入口](SKILL.md)

> 用 `$embedded-probe-debug` 核对这个工程的探针、目标芯片和固件。先列出连接、读取与退出的副作用，再整理可交给工作台的证据。

| 调试需求 | 工具和操作参考 |
| --- | --- |
| 查探针连接、批量执行下载校验、读内存快照 | Commander。 [连接与烧录](references/jlink.md) |
| 源码断点、变量观察、保存和定位 HardFault 现场 | GDB Server、Ozone、ELF/AXF。 [源码调试与故障现场](references/jlink-debug.md) |
| 抓运行日志、采集变量波形，定位中断耗时和任务抢占 | RTT、J-Scope、J-Link 后台读、SystemView、SWO/Trace。 [运行数据采集](references/jlink-capture.md) |
| 规划全程采样、检查缺段、切换点图或线图 | Python 检查采集覆盖，Matplotlib 按项目配置输出 PNG 或 SVG。 [波形设计](references/waveform-visualization.md) |
| 量产或脱机烧录、连接现场探针 | J-Flash、Flasher、J-Link Remote Server。 [量产与远程](references/jlink-operations.md) |

使用 MKLink 时，按任务调用已安装的 MKLink 工具和专属功能。 [MKLink 参考](references/mklink.md)

## 工作台交接

探针证据随实验目录归档，与 `experiment.yaml` 记录的板卡、固件版本和验证层次对应。`embedded-engineering-docs` 可继续读取证据用于报告。 [工作台证据交接](references/workbench.md)
