# 按需调用 EmberProbe

用户想看实时曲线、调整已有图表或导出图表历史时使用。已有文件直接分析。只查声明和地址时用[离线符号查询](watch.md)。一次读值可用已授权会话的 `variables_read`，无需添加监视项。

## 只读查询与现有面板导出

在 Debug Skill 根目录运行[只读命令](../scripts/ember.py)。`MCU_VARIABLES` 指向已核对的官方工具目录，包含 `scripts/sampling.js`、`scripts/read.js` 及相邻的官方 Bridge 依赖。使用本机受信任的 Node.js 和已在 VS Code 打开的 `PROJECT`。导出前通过已有图表或 `chart_panels_list` 确认面板编号。下面的示例导出面板 2 最近 10 秒的历史。

```sh
python -B scripts/ember.py status --tools MCU_VARIABLES --workspace PROJECT --out check01
python -B scripts/ember.py export --tools MCU_VARIABLES --workspace PROJECT --panel 2 --last 10 --out evidence/trend01
```

`status` 将回执存入当前目录下的新目录。`export` 的相对输出路径以工程为起点，且必须是工程内的新目录。导出命令只调用 `sampling.js --status`、`read.js --export-csv` 和第二次状态查询。即使采样已经停止也可以请求保留的图表历史。程序不会增删监视项、调整间隔、启停采样或连接目标。两次状态字段一致仅说明查询时一致，确认实时采集还要核对新样点。

查看 `receipt.json`、原始回复和标准错误日志。返回码 0 代表查询或导出命令完成。返回码 1 表示工具失败或回执和数据矛盾，例如行数与 `rowCount` 不符。返回码 2 表示参数错误或证据不足，例如面板编号缺失、会话状态变化、固件不匹配或历史已截断。若初次查询失败则停止，先核对 VS Code 扩展与 Agent Bridge。导出失败也会尝试复查状态并保留诊断。

查看 `history.csv` 的原始 UTC 首尾、前后未覆盖时长、各列有效点数和缺样。`coverage` 保持 `unverified`。需要独立分析时，将未改动的 `history.csv` 交给 `embedded-signal-analysis` 的 `scope.py analyze`，保留 `historyTruncated` 等限制。单次导出上限为 64 MiB，超过分析器 12 通道或 100000 行时另选通道或窗口。

## 复用工程与连接

可用 [panels.py](../scripts/panels.py) 核对指定面板。示例中的 `panel.json` 保存 `panel`、工程相对路径 `elf`、`elf_sha256` 和 `signals`。例如 `"signals":{"ctrl.i":{"unit":"A","scale":0.001,"offset":0}}`。变量使用原始符号名。首次运行只查询面板、工作区映像、监视列表和采样状态。工程应已在 VS Code 打开。Bridge 不可用时查看回执和日志。

```sh
python -B scripts/panels.py panel.json --tools MCU_VARIABLES --workspace PROJECT --out evidence/status
python -B scripts/panels.py panel.json --tools MCU_VARIABLES --workspace PROJECT --out evidence/trend --collect 5
```

`--collect 5` 等待五秒再导出最近五秒。另有授权时，用 `--add` 补齐该面板缺少的项，`--start` 在尚未采样时启动。可在配置内写 `interval_ms`，默认 200 ms，仅启动时生效。操作前核对探针占用，填写 `board_evidence` 说明映像与目标一致的依据。已有监视项和历史保留。程序退出后不会停止采样。部分更新失败时先查状态再决定下一步。

导出保留 `export/history.csv`，每个选中通道至少要有两个新点。`receipt.json` 记录导出跨度、有效速率和转换依据。转换按原值乘 `scale` 再加 `offset`。在 Analysis 中运行 `scope.py analyze scaled.csv --profile profile.json --out NEW`。UTC 历史不提供设备同步保证。

1. 核对当前工作区、构建目标、ELF、板卡及探针占用。读取已开放的 EmberProbe MCP 工具清单与参数定义。若使用官方 Agent Bridge 和配套工具，按安装版本的说明执行。下列名称来自官方接口，实际以当前会话提供的能力为准。
2. 用户说“看转速和电流”时，沿代码确认控制量、单位、缩放与更新位置。向工具传原符号或可解析的成员路径。重名时用明确的 `file::name`。以 DWARF 或源声明核对类型。`firmwareConsistency` 为 `mismatch` 时暂停依赖该映像的现场读数，核对板上版本。`unknown` 时说明缺少匹配证据。
3. 现场读取和新增监视项前核对授权，尤其注意已有共享采样正在运行的情况。复用已有会话，避免第二个采集进程抢占探针。导出已存在的图表历史无需重新连接。

## 按请求选择操作

| 用户要做的事 | 使用现有工具 | 成功依据 |
| --- | --- | --- |
| 在指定图表上看变量 | `chart_panels_list` 确认 `panelId`，用 `watch_list` 核对已有项，再用 `watch_add` 仅添加缺少的指定变量 | 复查目标面板、变量列表与各项错误，保留原通道和历史 |
| 开始或查看采样 | 先查 `sampling_status`。需要启动或调整时按当前工具定义操作，`sampling_configure` 仅用于用户要求的设置 | 复核 `starting`、`canRead`、`mode` 和 `chart_history_status` 中新样点。开关打开本身不能证明采到数据 |
| 查看刚才的波动 | 用 `chart_history_status` 确认时间范围，按面板与时段调用 `variables_export_csv` | 核对实际导出的原名、时间列、首尾和样本数。保留原文件和 UTC 起点，交 `embedded-signal-analysis` 的 `analyze` |

找不到面板时先检查已公开的打开图表操作，缺少该能力时给出在 EmberProbe 打开变量图表的短步骤。无可用扩展时交付核对过的符号清单，或复用已有的 [J-Scope](jlink-capture.md)。明确区分准备完毕、已添加变量、已有新数据三种状态。

若缺少 MCP，可在官方 `mcu-variables` 目录用 `node scripts/read.js --elf PATH_TO_ELF --list --json-array` 离线列出已选镜像的原符号。与[工程查询](project.md)对照摘要和根对象。官方 `inferredType` 可能只依据字节数，四字节浮点数也可能显示为 `u32`，优先看 DWARF 和源声明。

本机已配置官方 Agent Bridge 时可从同一工具目录执行以下命令。第一条查询状态。第二条示范从已核对的面板 2 导出最近 10 秒，执行时换成实际面板、用户指定时段及未使用的项目相对路径。图表历史导出无需启动采样。

```sh
node scripts/sampling.js --workspace PROJECT --status
node scripts/read.js --workspace PROJECT --export-csv --panel 2 --last 10 --output evidence/trend.csv
```

官方脚本的 `--add-to chart` 会更改监视列表。所核对版本的这个分支没有透传指定面板，存在多个面板时优先使用支持 `panelId` 的接口。用户指定的图表无法唯一定位时保留现状。导出后对照 `rowCount`、实际首尾时间与请求区间。分析配置使用完整列名，例如 `Motor1.SpeedLoop.Fbk [f32]`，单位另外确认。保留 `historyTruncated` 和缺样信息。

冻结与回看由外部图表处理。保留原有采样状态，避免为回看而停止采样、清空历史或结束调试。需要高速或同周期证据时先核对实收间隔和通道同步，按工程条件评估 HSS 或固件打包的 RTT 记录。

接口依据见 EmberProbe [变量工具](https://github.com/BakeSheep/EmberProbe-MCU-Flash-Debug/blob/ec53f1430e26f04260d2c82d08b350e94be70427/skills/mcu-variables/SKILL.md) 和[采样与导出](https://github.com/BakeSheep/EmberProbe-MCU-Flash-Debug/blob/ec53f1430e26f04260d2c82d08b350e94be70427/skills/mcu-variables/references/reading.md)。
