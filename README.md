# 嵌入式探针调试 Skill

`embedded-probe-debug` 用于嵌入式目标的调试接入、固件烧录校验、ELF/AXF 符号定位、存储器快照和运行数据采集。它把 MKLink 工作流中可复用的步骤整理成独立 Skill，按项目配置选择 J-Link、MKLink 或已有的 CMSIS-DAP/IDE 后端。

## 使用

将本仓库放入 AI 客户端的个人 Skill 目录，文件夹名为 `embedded-probe-debug`。保留 `SKILL.md`、`references/` 和 `agents/` 的相对布局。按选用的探针准备厂商工具或项目工具链。 [Skill 入口](SKILL.md)

> 用 `$embedded-probe-debug` 核对这个工程的探针、目标芯片和固件。先列出连接、读取与退出的副作用，再整理可交给工作台的证据。

J-Link 路径使用 SEGGER Commander 和 RTT 工具。MKLink 路径使用现有 MKLink 工具及其专属采集能力。 [J-Link 参考](references/jlink.md) · [MKLink 参考](references/mklink.md)

## 工作台交接

探针证据随实验目录归档，与 `experiment.yaml` 记录的板卡、固件版本和验证层次对应。`embedded-engineering-docs` 可继续读取证据用于报告。 [工作台证据交接](references/workbench.md)
