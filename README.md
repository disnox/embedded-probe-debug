# 嵌入式探针调试 Skill

`embedded-probe-debug` 是面向不同板卡和 MCU 的嵌入式探针调试 Skill。实板连接、烧录与采集使用 SEGGER J-Link 工具链。设备名、接口、速率、固件和采集通道由工程配置提供。

## 从调试问题出发

需要同步记录控制周期或检查修复效果时，见[采集与复测](references/recorder.md)。`recorder.py` 生成可关闭的 C 记录器。`panels.py` 可以复用指定的外部面板。`investigate.py` 复核多轮测量并列出反证和补采需要。

例如，用户问转速上升时为什么电流波动，先核对控制代码、工况与已有记录，找出能区分限幅、给定突变和反馈异常的变量。需要新数据时再规划采集。依据时间戳把观测结果与代码路径对应起来。

先用[工程查询](references/project.md)区分构建目标，定位变量和写入位置。只想[筛选 ELF 变量或保存记录](references/watch.md)时，可直接用命令行。用户要看曲线时，按需调用 [EmberProbe](references/emberprobe.md) 或复用工程已有的 J-Scope。已有文件可直接交给独立的 `embedded-signal-analysis`。这些外部工具按任务选用。

```sh
python -B -X utf8 scripts/project_inspect.py PROJECT
python -B -X utf8 scripts/project_inspect.py PROJECT --elf Debug/app.elf --query 转速给定 --query 实际转速 --query 交轴电流
```

第一条只用 Python 标准库。第二条需要 pyelftools，镜像路径相对于工程目录。两条命令均离线运行。支持 ARM 和 RV32 小端 ELF32。Cortex-M 可用 J-Link SWD 与 OpenOCD。[HPM6E8Y 在线采集](references/hpm.md)使用 J-Link JTAG 和 RISC-V SBA，支持已核对的 RAM 固件。封存后用 `python -B scripts/jlink_record.py plot SESSION --out NEW` 导出 Style B 的 PNG、SVG 和 CSV。

## 使用

需要捕获毫秒级变化时，先读[关联变量和同步采集](references/acquisition.md)。离线估算带宽和 RAM，再决定采用板端环形缓冲、结构化帧或外部仪器。现有工程未集成记录器时，先核对接口和资源，保留现有固件。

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

## 维护与复验

在 Python 3.10+ 环境运行 `python -B -m unittest discover -s tests -v`。临时 ELF 用例需要 ARM GCC 和 pyelftools，探针用例使用测试替身。路由评审见[场景表](evals/routing.json)。

Debug 维护[共享清单](shared-waveform.json)列出的 v1 CSV 与覆盖脚本。变更时先复核差异，更新版本、来源和 UTF-8 LF 文本摘要，再同步到分析包。两仓各自运行本地测试。维护者可运行 `python -B tests/test_shared.py PATH_TO_PEER` 检查同版本副本。原始记录始终按文件字节计算摘要。
