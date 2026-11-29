# MKLink 后端

目标路径需要 MKLink 专属烧录、SuperWatch、VOFA、SystemView 或厂商运行时采集时，按需查阅已安装的 `mklink-ai-probe` 对应操作页。以本机实际 MCP 工具定义或 CLI 帮助核对命令、版本和参数，维护一份设备会话。沿用该版本的流通道、地址范围、批量限制和停止顺序。

- MKLink 在线 pyOCD 路径筛选 MKLink 探针，部分操作还会将 CMSIS-DAP 身份映射到同一设备的 MKLink 命令端口。J-Link 使用 SEGGER 软件。其他 CMSIS-DAP 使用项目配置的通用后端。
- 一次性符号解析、内存读取、持续采集和波形回放具有不同前提。先核对运行固件、地址范围、读写属性与采集方式。已打开 GUI 或 MCP 连接时先确认会话是否能复用，停止流并按该版本流程释放后再切换会话。
- 通用工作流直接使用现有后端。厂商 GUI、远程部署、脱机烧录、安装更新、探针固件升级和普通串口/Modbus 走对应的专门入口。

详见 [MKLink AI Probe 功能说明](https://github.com/MicroKeen/Mklink-AI-Probe/blob/480743f065d2ae24bdbebd75b6f8c68c86a4e352/README.md)、[探针筛选源码](https://github.com/MicroKeen/Mklink-AI-Probe/blob/480743f065d2ae24bdbebd75b6f8c68c86a4e352/Mklink-AI-Probe/mklink/cmsis_dap/probes.py)。
