# 关联变量和同步采集

从 Skill 根目录运行命令，输出选新路径。离线步骤可直接执行。连接探针沿用已确认的板卡、运行状态、访问范围和退出条件。植入记录器需要工程评审和单独的固件变更授权。

## 从现象选观测量

```sh
python -B scripts/observe_plan.py PROJECT Debug/app.elf question.json --out selection
```

`question.json` 示例使用工程内的实例名和源码目录。

```json
{"question":"速度跟踪波动", "instance":"Motor1", "source_dirs":["src"],
 "aliases":["spd"], "required_roles":["command","feedback","actuator"],
 "select":{"command":"Motor1.SpeedLoop.Ref"},
 "metadata":{"Motor1.SpeedLoop.Ref":{"unit":"rpm","scale":1,"update_hz":1000,"source":"src/control.c:42"}}}
```

需要 pyelftools。`selection.json` 列出 ELF 摘要、候选、源码引用、赋值依赖和未决角色。`instance` 限定成员路径前缀。按作用域核实后可用 `pointers` 将局部指针名映射到根对象。脚本按文本查找，另核实宏、指针别名、编译分支、缩放和更新任务。`metadata` 只作记录，采集保留原值。`expected_sha256` 可绑定已确认构建。

在配置里加 `probe` 时，使用 [SWD](watch.md) 或 [HPM](hpm.md) 的探针配置，去掉 `symbols` 和 `units`。得到的 `draft-profile.json` 和 `draft-plan.json` 仅供审阅。`missing`、`ambiguous`、`unresolved` 和 `needs_review` 分别提示缺项、候选歧义、必需角色未决和元数据缺口。核实实例和固件后再生成正式计划。

## 选采集方式

```sh
python -B scripts/acquisition.py budget demand.json --out estimate
```

```json
{"channels":8,"band_hz":500,"pre_s":0.012,"post_s":0.35,"synchronous":true,
 "sources":[{"kind":"poll","hz":40},
            {"kind":"ram","hz":5000,"bytes":131072,"sync_evidence":"单次更新后整帧复制"}]}
```

按偏好排列 `poll`、`emberprobe`、`ram`、`rtt`、`serial`、`scope` 或 `logic`。`selected` 从 0 开始，空值表示均不满足。初筛取 `min_hz`、每周期 10 点、最短过渡 `rise_s` 内 10 点的最大值。`worst_gap_s` 填已测的最坏间隔。流式传输填有效载荷 `payload_Bps` 和可选 `frame_bytes`。需要预触发时，外部历史长度填 `history_s`。核对抗混叠、仪器带宽、缓存、探针负载与实际间隔。软件同帧只能证明指定更新点的一致性，传感器转换偏差仍要核实。

## 触发和读回

在小端、32 位 IEEE 浮点的 C11 工程中，先定义 `EP_CHANNELS` 和 `EP_CAPACITY`，再包含 [ep_ring.h](../assets/ep_ring.h)。使用静态分配的 `volatile ep_ring trace`，通道数 1 到 12，容量 2 到 100000 帧。RAM 估算为 48 字节加上每帧 8 字节计数和每通道 4 字节浮点数。单独测量记录器对任务时限的影响。

1. 停止生产者更新时调用 `ep_arm(&trace, epoch, schema, tick_hz, post_frames)`，返回 1 才开始。每轮使用新的非零 `epoch`。通道顺序或定义变化时更新 `schema`。
2. 由一个生产者在数据一致时调用 `ep_push(&trace, seq, tick, values, event)`。首次事件锁定本帧，保存指定数量的后续帧后冻结。`post_frames` 必须小于容量。预触发历史取决于触发时已经写入的帧数。
3. 核对缓存可见性、`EP_BARRIER` 发布顺序和地址区间。读取期间保持冻结。探针只取已冻结对象，读取前后校验头部。未用的尾槽在副本中填零。

```json
{"format":"ring","capacity":8,"epoch":7,"schema":42,"tick_hz":1000000,
 "channels":{"ref":"A","fb":"A"},"max_gap_s":0.00015,
 "pre_frames":5,"post_frames":2,"stride":1,"sync_evidence":"同一次更新后锁存"}
```

保存为 `ring.json`。若已有转储，执行第一条命令。若计划用探针读回，把此对象放入 `config.json` 的 `ring` 字段，另设 `symbol` 和 `probe`。第二条生成离线计划，第三条仅在已获现场授权并核实计划后运行。

```sh
python -B scripts/acquisition.py decode frozen.bin ring.json --out frames
python -B scripts/snapshot.py app.elf config.json --out plan.json
python -B scripts/snapshot.py app.elf config.json --plan plan.json --attach --out captured
```

已有 RTT 或串口结构化数据选 `format: frames`，输入为连续小端帧，每帧依次是两个无符号 32 位整数 `sequence`、`tick` 和各通道浮点值。按零起点填写 `trigger_index`。设备 CSV 选 `format: csv`，另填 `sequence`、`tick` 的列名。`stride` 指正常帧序号增量，邻帧计数增量必须小于半个计数范围。可用 `expected_frames` 发现整帧截尾。无硬件计数的仪器 CSV 直接交分析包，保留原时间单位和触发来源。

把包含 `frames.json`、`counters.csv` 和 `samples.csv` 的完整目录交 `scope.py device`。在线快照还要保留 `receipt.json`、`plan.json` 与 `frozen.bin`。负时间表示触发之前。序号连续仅覆盖文件内相邻记录。

## 从异常回到补采

```sh
python -B scripts/diagnose.py REVIEW checks.json --selection selection/selection.json --out findings.json
```

`REVIEW` 来自分析包 `scope.py`。`checks.json` 可填 `{"checks":["tracking","frozen"],"signals":{"feedback":"speed"}}`。还支持 `timing`、`fault`、`communication`、`oscillation`。`recorded_elf_sha256` 绑定记录与源码候选所用的 ELF。需要估算补采时，把采集需求放进 `budget`，程序按所需角色数重算。检查事实、反证方法与缺失信号，再决定是否补采。脚本不会改变量或启动采样。

用 [Style B](waveform-visualization.md) 绘制分析包生成的差值、频谱和 Bode 表。把表格和对应视图传给 `plot_waveforms.py`。`frequency` 配置使用严格递增的 Hz 列，`scale` 选 `linear` 或 `log`，对数轴排除直流点。
