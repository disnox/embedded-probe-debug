# 嵌入式探针调试 Skill

`embedded-probe-debug` 是面向不同板卡和 MCU 的嵌入式探针调试 Skill。实板连接、烧录与采集使用 SEGGER J-Link 工具链。设备名、接口、速率、固件和采集通道由工程配置提供。

## 使用

将本仓库放入 AI 客户端的个人 Skill 目录，文件夹名为 `embedded-probe-debug`。保留入口、参考文档和脚本的相对布局，实板操作使用工程已验证的 SEGGER 软件版本。缺少可用的 J-Link 或目标配置时，可继续做 ELF/AXF 符号解析、已有日志检查和离线绘图。 [Skill 入口](SKILL.md)

> 用 `$embedded-probe-debug` 核对当前工程的 J-Link、目标板和固件。先确认连接、读取与退出对目标运行的影响，再记录调试证据。

| 调试需求 | 工具和操作参考 |
| --- | --- |
| 查探针连接、批量执行下载校验、读内存快照 | Commander。 [连接与烧录](references/jlink.md) |
| 源码断点、变量观察、保存和定位 HardFault 现场 | GDB Server、Ozone、ELF/AXF。 [源码调试与故障现场](references/jlink-debug.md) |
| 抓运行日志、采集变量波形，定位中断耗时和任务抢占 | RTT、J-Scope、J-Link 后台读、SystemView、SWO/Trace。 [运行数据采集](references/jlink-capture.md) |
| 规划全程采样、检查缺段、绘制离线波形 | Python 检查采集覆盖，Matplotlib 按 Style B 同时导出 PNG、SVG 和 CSV。 [波形设计](references/waveform-visualization.md) |
| 量产或脱机烧录、连接现场探针 | J-Flash、Flasher、J-Link Remote Server。 [量产与远程](references/jlink-operations.md) |

## 工作台交接

探针证据随实验目录归档，与 `experiment.yaml` 记录的板卡、固件版本和验证层次对应。`embedded-engineering-docs` 可继续读取证据用于报告。 [工作台证据交接](references/workbench.md)
