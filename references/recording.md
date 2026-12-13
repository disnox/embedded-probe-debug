# 串口与分段记录

前台记录器适合已知时长的串口采集和离线重放。程序按接收顺序保存字节，分段边界可能落在一帧中间。还原整份数据再按协议解码。

## 离线试跑

```sh
python -B scripts/record.py start --file input.bin --out session --seconds 60 --segment-mib 1
python -B scripts/record.py verify session --join restored.bin
```

`--join` 指定会话外的新文件。仅检查时省略该参数。核对还原文件和原始输入的摘要，再按实际协议交给 `embedded-signal-analysis`。`record.json` 中的时间是主机收到字节块的相对时刻。串口或 USB 缓冲会引入延迟，帧间隔仍需设备时戳验证。

## 现场接收

物理串口需要 pyserial。先核对本次允许的端口、设备身份、8N1、速率和占用。打开串口可能造成 DTR 或 RTS 瞬时变化，部分目标会复位或进入下载模式。程序关闭两条控制线的主动置位，操作系统与转换器的瞬态仍需确认。只接收，不发送协议命令。以下参数为示例。

```sh
python -B scripts/record.py start --port COM7 --baud 115200 --seconds 600 --idle 20 --limit-mib 32 --segment-mib 4 --reserve-mib 128 --out bench01
python -B scripts/record.py verify bench01 --join bench01.bin
```

8N1 的字节率上界约为波特率除以 10。估算记录时长和还原副本占用后再选预算。单会话最多 4,096 段。记录器逐段同步数据，登记 SHA-256、字节数与接收首尾时间。每轮使用新目录，保留未完成的段和已保存记录。

| 情况 | 处理 |
| --- | --- |
| 读到文件末尾或到达时限 | 核对实际字节数、序号、首尾时间。退出 0 只说明得到非空记录并按条件正常停止 |
| 空记录、容量限制、磁盘预留或空闲超时 | 退出 1，保留已封存段，检查停止原因和未覆盖时段 |
| 格式错误、文件受损、设备异常 | 保留现场和 `current.part`，未封存会话不能按完整记录合并 |

记录器不会自动重连、覆盖旧段或补造丢失帧。硬断电、文件系统故障可能连状态更新也未能持久化。出现多余尾段、摘要不符或会话仍在记录时先保存副本，分别核对可用范围。长时无人值守运行还需项目端的运行监护、现场停止条件与实测吞吐数据。
