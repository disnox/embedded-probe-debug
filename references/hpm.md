# HPM6E8Y 在线读数和波形

适用范围为 HPM6E8Y 的 RV32 小端 RAM 工程，单个 5 位 IR 的 JTAG TAP，RISC-V DTM 0.13、7 位 DMI 地址和 32 位 SBA。已验证的链路使用 3.3 V 参考电压、J-Link V9.78 和 4 MHz JTAG。不同工程按板卡资料核对探针序列号、供电、速率、固件及内存图。其他 HPM 型号、Flash XIP、不同 TAP 链和缓存一致性未知的内存区域先做离线分析。

## 生成计划

从 Skill 目录运行。离线阶段使用 pyelftools。示例值仅说明格式，按本次工程替换。通道按 `symbols` 顺序记录，每次 1–12 路。用原符号和 DWARF 确认 `u32`、`i32`、`f32` 的独立变量或嵌套成员。DLM 范围可以收窄，根对象须完整位于范围内。结束地址不含在内。

```json
{
  "driver":"hpm-jtag-sba", "target":"HPM6E8YxGNx",
  "board":"lab-01", "session":"idle-01", "probe_sn":123456789,
  "speed_khz":4000, "initial_dmcontrol":0,
  "sram":["0x00200000","0x00240000"],
  "symbols":{"diag.samples":"u32","sensor.bus":"f32"},
  "units":{"sensor.bus":"V"}
}
```

```sh
python -B -X utf8 scripts/jlink_record.py plan app.elf watch.json --out reviewed.json
```

`initial_dmcontrol` 填会话开始前已核实的值。一般空闲时为 0。已知前一工具退出后留下 `dmactive=1` 且已核实独占时才填 1。状态意外时先确认探针占用，避免靠修改期望值重试。检查计划中的地址、字段顺序、ELF SHA-256 和 32 个 ILM 指纹地址。指纹取自入口所在只读可执行段，在 `[0, 0x40000)` 内均布。抽查用来排除明显的错版，仍需核对构建和下载台账。

## 限时采集

需已授权的台架和经核实的运行状态。现场使用 pylink-square 和 SEGGER 库。驱动以原始 JTAG 方式读系统总线，不发送 CPU 停核、复位、运行或写目标内存命令。会临时设置调试模块、SBA 控制与地址选择器，读取会占用总线。先核对工作负载允许的开销。`--dll` 可指定受信任的本机 SEGGER 动态库绝对路径。工具默认使用本机 PyLink 的选择。

```sh
python -B -X utf8 scripts/jlink_record.py jlink app.elf watch.json --plan reviewed.json --attach --hz 40 --seconds 5 --out run01
```

每次连接前重算计划。驱动核对探针、参考电压、IDCODE、DTMCS、运行状态和 SBA 配置，在读取 DLM 前和采完后比对 ILM 指纹。退出时关闭地址触发再恢复选择器、SBCS 和 DMCONTROL，复查运行状态。遇到断链、状态异常、错版或退出核对失败时查看 `status.json` 的 `reason`、`detail` 与 `probe`，未确认恢复时保留现场并按台架规则检查，避免继续采集。程序不自动复位或下载。

## 出图与分析

`sealed` 表示记录完成且通过退出检查。`samples.csv` 是每组读完时的主机时刻，`midpoints.csv` 同行同列记录各字读操作中点，均相对采集开始、单位为秒。两者都不能代表控制器内同一周期的快照。比较请求组数、实收组数、最大间隔与读取耗时。控制器刷新率单独从其计数器或时钟核对。

```sh
python -B -X utf8 scripts/jlink_record.py plot run01 --out figure01
```

命令离线运行。按需加 `--view view.json` 指定[子图、颜色角色和单位](waveform-visualization.md#绘图配置-viewjson)。仪器逐字读数优先用点图。输出目录内的 `overview.png`、`overview.svg` 和 `overview.csv` 共用一个时间轴，保留异步空格。`coverage.json` 逐通道检查，`bundle.json` 记录来源及产物摘要。

独立分析包可通过 `python -B scripts/scope.py recording SESSION --out NEW` 复核按组观测的趋势。若要测边沿或延迟，请按各通道的中点另行分析，并说明主机读取的不确定性。确认同拍关系需要目标端同步记录。
