# 采集与复测

## 先找同步点

按[工程查询](project.md)运行 `observe_plan.py`。在 `selection.json` 查看 `flow.calls` 的实参、`flow.writes` 的读写位置和调用链。它按简单 C 表达式跟踪成员和常量下标，最多追踪六层。宏、同名函数、间接调用、运行期指针切换和局部变量遮蔽需要沿源码核对。源码推断不提供在线地址。

用 `required_roles` 给出必须同轮保留的角色，`channel_limit` 限制每轮通道数。优先保留指令与反馈，再选执行量、状态和直接依赖。`strategy.rounds` 列出每一轮。可传[采样预算](acquisition.md)的 `budget`，程序按实际组宽重算。若 `blocked` 非空，先解决缺少反馈、通道不足或实例歧义。核对多个根对象确属同一次实验后才填写 `confirmed_instances`。跨轮可比较相同激励下的统计量，不能拼成同一控制周期。不同更新率的变量要分别检查刷新周期。

## 生成记录器

以下示例在 20 kHz 控制环中每四拍保存一次，记录阈值上穿前 12 ms 和后 350 ms。把示例中的来源改成工程中可直接读取的字段。`scale` 是乘数。确认两路值在同一次调用前都已更新，记录真实同步依据。

```json
{
  "inputs":{"ref":{"source":"ctrl.ref","unit":"A"},"fb":{"source":"ctrl.fb","unit":"A","scale":0.001}},
  "control_hz":20000,"divide":4,"tick_hz":1000000,"max_gap_s":0.00021,
  "pre_s":0.012,"post_s":0.35,"band_hz":400,"ram_bytes":40000,"epoch":7,
  "environment":"simulation","session_id":"step-07","sync_evidence":"同一控制任务更新后复制两个字段",
  "trigger":{"mode":"rising","signal":"ref","level":0.5}
}
```

```sh
python -B scripts/recorder.py generate spec.json --out generated
python -B scripts/recorder.py verify generated app.elf --ram 0x20000000 0x20020000 --out layout.json
```

1. 仅在一个生产者的 C11 源文件中，先声明信号，再包含 `ep_hook.h`。编译时用 `EP_ENABLE=1` 启用。关闭时 `ep_begin()` 返回 0，`ep_record` 的实参不会求值。应用功能不得依赖这两个调用的副作用。
2. 在生产者停止时调用一次 `ep_begin()`。在固定采样点调用 `ep_record(seq, tick, event)`。`seq` 每个控制周期加一，`tick` 是自由运行的 32 位计数。`software` 锁存分频间隔内的事件，`rising`、`falling` 和 `change` 只检查保留帧，窄脉冲需另行锁存。预触发不足时累计 `ep_early` 并等待下一次事件。每次采集更新 `epoch`，不要在读取时重启记录器。
3. 按项目构建并复核链接映射。`verify` 适用于 32 位小端 ARM 或 RISC-V ELF，RAM 区间左闭右开。`ring_bytes` 只含记录对象。另核算静态辅助变量、栈、堆及其他分区。缓存一致性、内存屏障和中断嵌套由目标工程保证。确认 `state` 为 3 后，按[冻结读取](acquisition.md)使用 `ep_trace` 和生成的 `ring.json`，检查序号、时钟、窗口、缺样和触发位置。
4. 测量开销时，在包含头文件前定义低扰动的 `EP_CLOCK()`。冻结后记录 `ep_calls` 和 `ep_worst`，连同 `elf_sha256`、`epoch`、计数器频率 `clock_hz` 和允许的周期占比 `max_fraction` 写入计时文件。字段名分别为 `calls` 和 `worst_ticks`。向 `verify` 加 `--timing timing.json`。缺计时证据时返回 `unverified`，超限返回码 1。再比较关闭与启用记录时的中断总时长、最大抖动和超期次数，核对测量开销和控制周期余量。

## 核对修复

对 Development 准备并由 Analysis 比较的试验运行 `python -B scripts/investigate.py TRIAL`。`findings.json` 逐轮记录假设、阈值、观察值、反证、缺少的通道和下一次预算。症状消失只说明本轮没有复现。若需补采，先核对缺少的角色与同步点，再创建新记录。用 Testing 的判据检查其他指标有无退化。
