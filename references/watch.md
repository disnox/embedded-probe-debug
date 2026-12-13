# 运行中变量观测和回读核对

已在使用 J-Link 工具时优先沿用[现有采集会话](jlink-capture.md)。需要图表时按需调用 [EmberProbe](emberprobe.md)。仅需记录时按实际连接选用 J-Link 或已有的 OpenOCD，避免同时占用同一探针。

## 离线检查变量

先看构建配置和用户指定的目标。多份构建产物可运行 `python -B scripts/elf_symbols.py scan PROJECT` 列出 ARM 和 RV32 的 ELF、AXF 和 OUT 候选。修改时间只供查找，另核对板上版本。用 `python -B scripts/elf_symbols.py list firmware.elf --query speed` 按原符号或编译单元筛选，可加 `--sram START END`。结果包含文件摘要、地址和可确认的 DWARF 标量类型。类型为空时回到源码核对，用户描述的中文含义须有命名、注释或使用位置支持。

下文的 J-Link SWD 和 OpenOCD 计划面向 Cortex-M。HPM6E8Y 的 RAM 工程可用[独立的 JTAG/SBA 后端](hpm.md)。现场观测优先使用工程已验证的只读遥测入口，确认设备、固件、权限、单位和时钟。JTAG IDCODE 和参考电压可以验证链路，固件身份需另外核查。部分探针在连接 CPU 时会短暂停核。功率状态不明时避免暂停 CPU。

## J-Link 限时记录

从 Skill 目录运行。离线计划依赖 pyelftools。按工程资料填写下方配置，`target` 换成 SEGGER 器件名，再加入 `probe_sn` 和 `speed_khz` 两个整数，分别表示探针序列号和 SWD 速率。`units` 可按符号提供核实过的单位。先离线生成并审阅地址、类型、读段和 ELF 摘要。

```sh
python -B scripts/jlink_record.py plan firmware.elf watch.json --out reviewed.json
```

只有用户授权本轮现场采集，已核对固件、探针独占、目标支持运行中读以及连接和退出对暂停与复位的影响后，才执行下一条。现场需 SEGGER J-Link 驱动和 pylink-square。脚本重新比对计划，合并相邻的已选地址，遇到暂停、读失败或 ELF 变化时中断。

```sh
python -B scripts/jlink_record.py jlink firmware.elf watch.json --plan reviewed.json --attach --hz 100 --seconds 10 --out run01
```

请求范围为 1–1000 Hz，每次 0.1–3600 秒且最多请求 100 万点。主机逐轮读完后计时。报告实收速率、最大间隔和读耗时。`status.json` 为 `sealed` 时可在分析包运行 `python -B scripts/scope.py recording SESSION --out NEW`。仅验证文件流程时可用 `python -B scripts/jlink_record.py simulate --seconds 1 --out trial`，输出标记为模拟。

## 变量配置与 OpenOCD 计划

使用 pyelftools 读取匹配的小端 ARM ELF。以下配置只描述一个示例。根据实际链接文件、调试会话和板卡记录填写 `board`、`session`、`target` 与 SRAM 范围，结束地址不包含在内。

```json
{
  "board":"lab-A", "session":"run-17", "target":"example.cpu",
  "sram":["0x20000000","0x20004000"],
  "symbols":{"feedback":"f32","state":"u32"}
}
```

```sh
python -B scripts/watch.py plan firmware.elf watch.json --out plan.json
```

两种计划都接受四字节对齐的 `f32`、`i32`、`u32` 独立对象及可由 DWARF 确认的嵌套成员，例如 `"Motor1.SpeedLoop.Fbk":"f32"`。整个根对象必须唯一、可写、无地址别名并位于核准的 Cortex-M SRAM 范围。只读取选中的字。已知类型冲突或无法核实成员偏移时拒绝生成计划。独立符号缺少调试类型信息时，仍须对照源声明，指针、数组可能与标量同宽。详见[工程查询](project.md)。

## 有限采样

现场由项目记录确认板卡身份、目标当前运行状态、固件与 ELF 对应关系、探针占用、读操作开销和会话授权。Tcl 端口须为已知且允许访问的本地服务。以下为示例，计划中的 `board` 和 `session` 是人工绑定信息，脚本无法通过目标名核实实板身份。

```sh
python -B scripts/watch.py sample firmware.elf watch.json --plan plan.json --port 6666 --count 200 --interval-ms 20 --out run17
```

可选的离线分析在分析包目录执行。用已完成记录的实际路径替换 `RUN`。

```sh
python -B scripts/scope.py analyze RUN/samples.csv --profile RUN/profile.json --out review17
```

采样器重新解析计划并核对 ELF 摘要，连接 `127.0.0.1`，每轮在读取前后检查 `target current`，只对计划内的地址调用 `read_memory`。参考 [OpenOCD 目标配置](https://openocd.org/doc/html/CPU-Configuration.html)与[读内存命令](https://openocd.org/doc/html/General-Commands.html)。程序不发暂停、复位、继续、烧录或写内存命令。必要时在项目端验证运行中访问对时序和缓存的一致性影响。

终端定期输出当前读数，完整样本保存在 CSV 中。`time_s` 是本轮顺序读取完成时的主机时间，多变量读数可能跨越多个控制周期。一次可请求 1 至 100,000 个样本，单点可查看终端与 CSV，出图需要至少两点。以实际间隔与 `max_read_s` 评估吞吐。采集中断时保留 `.part`，先核实目标状态。保存的 `profile.json` 用请求周期的 1.5 倍作为初始长间隔提示，正式交接按测试计划复核。

## 调参后核对回执

写操作仍由项目授权入口执行。事先登记变量、旧值、限制、作用期、操作编号和恢复条件。以下示例只读核对两份记录。

```sh
python -B scripts/watch.py audit change.json receipt.json
```

两份记录均包含 `board`、`session`、`symbol`、`operation_id`、`elf_sha256` 和 `before`。变更单另含 `min`、`max`、`requested` 与绝对容差 `abs_tol`。回执应来自实际操作，带 `state` 和独立读取的 `readback`。仅当身份相符、状态为 `applied`、前值和回读均在约定范围内时，才报告 `readback_matches`。`mismatch` 表示数值冲突，`unconfirmed` 表示未确认。两者都需要先核对现场，避免重复写入。回读一致无法证明重启后仍保留，也无法单独证明系统行为满足要求。
