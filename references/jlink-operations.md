# 量产烧录与远程调试

## J-Flash 与 Flasher

用项目已审阅的 `.jflash` 文件锁定目标、接口、Flash bank 和生产步骤。核对 J-Flash 授权和探针能力，绑定指定探针。执行前核对本次镜像、覆盖区间、擦除策略、Bootloader/参数区保留项和结束时的目标状态。量产流程先在指定测试板验证下载、回读与恢复状态，再按批次运行。

J-Flash 的 `-auto` 根据项目中 Production Programming 选择的步骤执行。显式打开本次数据文件以固定镜像。此例使用已审阅的 HEX 文件，BIN 还需按手册传入装载地址。

```powershell
& '<JFlash.exe 路径>' '-openprj<项目文件路径>' '-open<本次固件.hex>' -auto -exit
```

检查进程返回码与操作日志，记录镜像摘要、验证范围、结果与板卡标识。需要脱机烧录时，按 SEGGER Flasher 的型号与项目设置核对站点烧录模式。先确认下发的镜像和配置与测试板验证记录一致。 [J-Flash 手册](https://kb.segger.com/UM08003_JFlash) · [SEGGER Flasher](https://www.segger.com/products/production/flasher/)

## J-Link Remote Server

使用现场已配置且授权的直连或隧道入口。和现场操作者核对探针、目标板、连接占用、当前状态与停机手段。先核对对端身份与连接方式，再沿用同一烧录、观察或调试流程。日志保留会话时间、操作和结果，连接凭据留在项目的凭据管理渠道。

断链后先由现场或项目状态源确认目标是否暂停、正在烧录或已恢复。依据实际状态选择继续或恢复方案。 [J-Link Remote Server](https://kb.segger.com/J-Link_Remote_Server)
