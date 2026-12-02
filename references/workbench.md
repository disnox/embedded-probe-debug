# 工作台证据交接

优先使用项目已指定的实验目录和文件名。工作台已有 `experiments/EXP-…/` 时，直接在该实验登记探针证据。引用历史记录时注明对应固件、配置与观测时间。

- **版本与条件**。沿用现有 `experiment.yaml` 的 `experiment_id`、`board_id`、`hardware_revision`、`firmware_commit`、`verification_level` 和 `remaining_validation`。记录固件 SHA-256、匹配的 ELF/AXF、构建选项及影响结果的本地差异。实验负责人维护验证层次和整包状态。
- **探针证据**。保存 J-Link 工具版本、探针身份、目标内核、接口和速率。记录批准的操作、实际读写或校验范围、开始和结束时间及目标状态。目录有约定时沿用约定，否则可用 `probe/` 保存一次会话的命令副本、原始日志和简短说明。失败或中断时保留当时的日志和状态。
- **原始数据**。保留项目已有的 `raw_capture.csv` 或原始二进制格式。记录运行状态来源、采集工具与模式、通道与单位、时间基准、采样周期和已知缺样。变量趋势保留变量与固件符号的对应关系。中断和任务分析附固件插桩状态与事件溢出情况。故障现场保留寄存器或栈帧原值，另附地址映射和证据限制。
- **结果依据**。记录本次操作的终态、故障码和触发条件，注明阈值由采集脚本、台架或固件设置。派生指标和波形引用同一次采集的原始记录。验证持久化时保存重启前后的回读。
- **波形证据**。原始采集留在 `raw/` 或项目指定位置。记录采集目标和时钟设置，生成 `coverage.json`。将 `waveforms/` 中的覆盖结果、全览与放大图的同名 PNG、SVG、CSV、绘图配置和必要的转换记录关联到本轮原始采集。保存局部窗口、时钟对齐依据和滤波参数，供复画与核查。
- **下游消费**。台架编排归档实验，分析及分诊维护 `metrics.json` 和 `triage.json`，文档 Skill 读取实验目录和 `waveforms/` 并运行 `--evidence-dir` 检查。探针会话只提供事实和引用，下载校验、实机行为及故障根因各由对应证据支持。

契约见 [embedded-engineering-docs 实验证据包对接规范](https://github.com/disnox/embedded-engineering-docs/blob/f4fbb9dc982f54a7fd3687b30d2b4b8cea3c017f/references/core/evidence-bundle-contract.md)。
