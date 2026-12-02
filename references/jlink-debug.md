# GDB、Ozone 与故障现场

## 源码与变量调试

先锁定实板运行镜像与 ELF/AXF，核对链接地址和符号。用 GDB 记录寄存器、回溯和变量检查结果，用 Ozone 做图形化单步、内存、寄存器以及带源码的 Watch。已有 Ozone `.jdebug` 或 IDE 配置时，先审阅启动模式、初始化回调以及下载、复位、断开后的行为，再复用。

在允许目标暂停的调试板上，可以用项目对应的 GDB Server CLI 和交叉 GDB。以下以 Windows 和已确认支持 `-USB` 的版本为例，先替换各项并检查项目初始化脚本。

```powershell
& '<J-Link GDB Server CLI>' -USB '<探针序列号>' -device '<SEGGER 设备名>' `
    -if '<SWD 或 JTAG>' -speed '<kHz>' -localhostonly -port 2331 -noreset -halt
```

在另一终端用匹配的 `arm-none-eabi-gdb` 打开 ELF。确认连接和暂停符合本次任务后执行。

```gdb
(gdb) target remote localhost:2331
(gdb) info registers
(gdb) bt
(gdb) info locals
```

- `-noreset -halt` 请求在连接时暂停目标并跳过 GDB Server 的复位步骤。运行中接入需核对 `-nohalt -noreset` 在当前版本和目标的实际行为，以及 GDB/IDE 初始化脚本、自动断点和退出行为。需要保持控制循环连续时，优先使用已验证的后台采集路径。
- 单步、断点和数据观察点会打断执行时序。下断点前确认断点类型、可用资源和停止条件。GDB 可用 `hbreak <位置>` 请求硬件断点，用 `watch <表达式>` 观察数据变化，检查调试器实际分配的资源。记录暂停与恢复时机。观察优化过的变量时标记 `optimized out`、符号位置变化或内联造成的限制。
- 变量写入仅用于当前任务授权的调试。写前核对符号类型、初值、目标状态和固件允许的范围。需要用 GDB 调整符号时，先用 `print <符号>` 记录初值，执行 `set variable <符号> = <值>`，再回读并按约定恢复或交接。涉及执行机构的运行指令、保护阈值和持久化参数时，使用项目规定的接口。

相关工具说明见 [J-Link GDB Server](https://kb.segger.com/J-Link_GDB_Server) 和 [Ozone](https://www.segger.com/products/development-tools/ozone-j-link-debugger/)。

## Cortex-M HardFault 现场

1. 先保全首次现场。优先读取项目已有的故障记录和故障前采样。允许暂停时，记录当前栈指针、异常入口的 `EXC_RETURN`、异常栈帧及核心支持的故障状态寄存器，例如 `CFSR` 和 `HFSR`。下载、复位和清故障放在现场保存之后。
2. 按具体内核和异常返回状态判断当时使用的 MSP/PSP 及栈帧类型，核对内存范围。仅在对应有效位置位时采用 `MMFAR` 或 `BFAR` 的值。区分异常处理函数当前的 PC 与异常帧保存的 PC/LR，标记栈损坏、非精确总线错误和优化导致的不确定性。
3. 用该镜像的 ELF 做离线地址映射，例如 `arm-none-eabi-addr2line -a -f -C -e <匹配的ELF> <已核对的异常帧PC>`。结合反汇编、源代码和寄存器状态说明能定位到的指令与待验证假设。保留原值、映射结果和采集条件。
