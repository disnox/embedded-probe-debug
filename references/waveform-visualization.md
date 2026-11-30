# 波形采集与出图设计

同一轮调试使用一份原始采集和统一时间基准。从采集计划开始确定全程覆盖范围，保存记录后检查覆盖，再按通道选择点图、线图或全览与放大视图。

## 采集计划与覆盖检查

1. **先确定时间窗和信号**。以待观察的过程为单位，包含激励前基线、运行或校准的全部阶段、停止或保护动作，以及恢复后的观测窗口。提前列出关键事件、必要通道、各通道单位、时间基准和允许的最大采样间隔。按最短待观察变化和当前采集能力选采样间隔。通道数、单条记录大小、采样间隔、预计时长决定传输和存储预算。
2. **选采集方式并实测吞吐**。按台架现有能力优先录制整个过程。需要同一控制周期的多通道数据时用目标端同拍记录，保留目标时间戳。长时程和短瞬态的时间分辨率要求差异较大时，录制全程趋势，另用合适的触发采集记录高速窗口，保存两份记录的对齐锚点和误差。对零散快照保留实际时间和原始值。J-Link 后端的选型见[采集与跟踪](jlink-capture.md)。
3. **先开始采集，再触发过程**。采到约定的末端状态和恢复窗口后再收尾。保存完整原始记录、后端版本、实际采样间隔、丢帧或溢出依据及采集开销。异步数据使用记录当时的时间戳，归到已核对的同一时间轴后导出 CSV。空白单元格表示该时间点缺值或该通道无有效观测。
4. **检查全程，再选视图**。保存 [覆盖检查](../scripts/waveform_capture.py) 的结果。发现部分覆盖时记录缺失的窗口、通道或丢样证据。需要补采时按项目方式补齐对应观测。绘图窗口可以缩放，原始采集与覆盖检查保留全程。

### 采集记录 `capture.json`

沿用实验目录约定。一份 `capture.json` 对应一个 CSV 时间序列，记录采集事实和事先确定的覆盖目标。以下示例的 CSV 列为 `time_ms,target_v,output_v,enable`，计划覆盖 0–50 ms。

```json
{
  "mode": "triggered",
  "time": {"column": "time_ms", "unit": "ms", "source": "Scope trigger clock", "max_gap_s": 0.002},
  "window_s": [0, 0.050],
  "required_columns": ["output_v", "enable"],
  "loss": "none",
  "loss_evidence": "Acquisition counter and exported sample count agree"
}
```

- `mode` 可选 `continuous`、`triggered` 或 `snapshot`。CSV 使用 UTF-8 表头、严格递增的时间戳和有限数值，至少两行。时间列支持 `s`、`ms`、`us`、`µs`。`window_s`、`max_gap_s`、事件和绘图窗口均使用秒，沿用 CSV 的时间原点。`time.label` 可自定义横轴名称。
- `required_columns` 只列整个目标窗口内应有有效观测的通道。缺值检查包含覆盖窗口首尾所需的边界样本。仅在部分阶段有效的信号保留为空值，按需为该段规定独立采集窗口。`loss` 为 `none`、`detected` 或 `unknown`，`loss_evidence` 引用原始日志、序号、计数器或仪器记录。
- `covered` 表示已记录的采集覆盖声明的起止时间、必要通道和最大采样间隔，且能核对来源侧的丢样情况。`partial` 表示有已知缺口或仅有快照。`unverified` 表示覆盖窗口、间隔、通道或丢样依据不充分。结果包含实际窗口、采样间隔、长间隔数、各必要通道缺值及原因。覆盖结论对应采集规格，硬件测试结论继续由用例判据确定。

## 绘图配置 `view.json`

[绘图脚本](../scripts/plot_waveforms.py) 使用同一份 CSV 生成 PNG 或 SVG。`kind` 描述信号语义，`style` 选择呈现方式。同一物理量在不同视图保持颜色一致，配置优先级为命令行 `--style`、通道 `style`、子图 `style`、语义默认。命令行切换适用于非状态轨，状态轨默认保持阶梯线。

| `style` | 呈现方式 |
| --- | --- |
| `points` | 逐个显示实测点，适合快照、离散观测或核对原始样本 |
| `line` | 按时间连接相邻有效样本，长间隔和空值断线 |
| `line_points` | 在线图上叠加原始样本点，便于核对峰值和边沿附近的采样密度 |
| `step` | 保持上一个已观测状态到下一个样本，适合开关量和离散状态 |

### 五种通道模板

| `kind` | 适用信号 | 默认组织与配置 |
| --- | --- | --- |
| `continuous` | 位置、位移、温度、慢变电压 | 同一量纲用一轨，保留上下空间，关注通道用 `summary` 报告原始极值 |
| `noise` | 原始 ADC、速度反馈、振动、纹波 | 原始曲线用细线，可叠加 `role: "trend"` 的已算趋势列，`baseline` 指定适用的物理或标定基线 |
| `comparison` | 给定与反馈、输入与响应 | 同一对使用同色，`role: "reference"` 用虚线，残差按需作为派生列用独立轨 |
| `wrapped` | 周期角、相位或环绕计数 | 指定 `period` 和可选的 `origin`。`wrap: "vertical"` 在回绕后首个样本的时刻用同色竖线连接相邻实测角度，`wrap: "break"` 在边界断开。两种线图均用空心点标出回绕后的首个样本 |
| `state` | 开关、阶段、状态机、故障 | 独立的阶梯轨，`binary: true` 使用 0/1 刻度，`edge_labels` 可选关注的进入状态 |

周期折线假定相邻有效采样间的真实转角小于半个周期。超过半周期的相邻角差作为回绕边界。采样无法满足该假定时使用点图。回绕竖线定位在采样时刻，真实边沿须由相应采集证据确定。角度误差使用同一参考系、单位和时间基准，同时记录差值方向与折叠区间。

### 四层版式

- **标题与摘要**使用实验元数据中的设备、固件、工况、采集时间和采样时钟。视图摘要随窗口显示时长、有效时间行数、所选列的空值数、超间隔次数、事件标记数和关注通道原始极值。稳态均值使用项目确定的窗口，异常计数使用可回查的判据。
- **时间轴与事件**在同一视图共享时钟和显示单位，仅末行保留横轴文字。已核对的触发和异常窗口用跨轨虚线或区间底色。轮询到的状态边沿标记在首次观测到新状态的样本。
- **子图与颜色**按照调试顺序布置同量纲的通道，给定和反馈用同色不同线型，图例放在绘图区外。不同采集重复使用同一颜色映射。
- **全览与放大**从同一 CSV 生成。全览展示采集首尾和过程各段，放大图记录精确时间窗。滤波参考线记录滤波方法、参数和延迟，极值仍由原始样本计算。

### 场景预设

| 场景 | 推荐布置 | 检查项 |
| --- | --- | --- |
| 电机、驱动与编码器 | 目标与反馈、原始速度、d/q 电流、周期角、阶段、使能 | 换向、位置和角度跟踪、校准阶段、限幅事件，明确转子轴与输出轴 |
| 电源、启停与保护 | 输入电压、输出电压与电流、EN、PG、故障 | 建立时间、浪涌、欠压、门限与保护动作的时间差 |
| 控制环路与传感器 | 参考与反馈、原始与滤波量、控制输出、残差 | 超调、稳态误差、限幅、滤波延迟和噪声 |
| 状态机、调度与通信 | 阶段、错误码、周期计数或延迟、事件 | 状态跳转、停留时间、超时、重试、丢样和周期抖动 |

### 运行示例

绘图使用可导入 Matplotlib 的 Python。以下配置沿用上面的 CSV 和采集记录。

```json
{
  "title": "Power enable and output response",
  "context": ["Board A", "fw example", "12 V input"],
  "summary": ["output_v"],
  "events": [{"time_s": 0.025, "end_s": 0.030, "label": "Trigger window"}],
  "panels": [
    {"kind": "comparison", "label": "Output", "unit": "V", "style": "line_points", "series": [
      {"column": "target_v", "label": "Target", "role": "reference", "style": "line"},
      {"column": "output_v", "label": "Measured"}
    ]},
    {"kind": "state", "label": "EN", "binary": true, "series": [
      {"column": "enable", "edge_labels": {"1": "EN high"}}
    ]}
  ]
}
```

```text
python <skill目录>/scripts/waveform_capture.py capture.csv capture.json --output waveforms/coverage.json
python <skill目录>/scripts/plot_waveforms.py capture.csv view.json waveforms/overview.png --capture capture.json --style line
python <skill目录>/scripts/plot_waveforms.py capture.csv view.json waveforms/zoom.svg --capture capture.json --style points --window 0.020 0.040
```

`context`、`summary` 和 `events` 可省略。`summary` 引用图中的列。省略事件 `end_s` 时使用单时刻虚线。保留旧配置的内联 `time`、`kind: "line"` 及 `points: true` 用法。新配置从 `--capture` 读取时间设置。需要中文字体时可加 `--font <字体文件>`。

## 验收与交接

用同一 CSV 切换点图、折线和带点折线，核对实际样本数、原始峰值和时间戳。对周期角检查正反向回绕与缺样段，独立状态轨保持时间一致。用全程记录、缺段记录和证据不足的历史记录核对三种覆盖结果。原始记录、采集元数据、转换过程、配置和派生图沿用[工作台证据交接](workbench.md)归档。
