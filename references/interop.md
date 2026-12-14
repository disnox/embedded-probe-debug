# 五个嵌入式 Skill 的统一交接约定（v2.0.0）

五个 Skill 均可独立安装与使用。跨 Skill 协作时，统一通过 `embedded-exp-v2` 实验目录和 `v2.0.0` JSON 文件契约交接，禁止跨仓库直接导入内部 Python 模块。

## 角色与产物归属

| Skill | 角色 (`role`) | 写入产物 (`writes`) | 主要读取 (`reads`) |
| --- | --- | --- | --- |
| `embedded-development` | `development` | `task` | `experiment`, `plan`, `results`, `findings`, `matrix`, `report` |
| `embedded-vibe-testing` | `testing` | `experiment`, `plan`, `checkpoint`, `results`, `matrix` | `coverage`, `analysis`, `findings` |
| `embedded-probe-debug` | `debug` | `coverage`, `findings` | `experiment`, `plan`, `analysis` |
| `embedded-signal-analysis` | `analysis` | `analysis` | `experiment`, `plan`, `coverage` |
| `embedded-engineering-docs` | `docs` | `claims`, `report` | `experiment`, `plan`, `coverage`, `analysis`, `findings`, `results`, `matrix` |

## 统一实验目录与验证层次

- 元数据文件统一为严格 JSON：`experiment.json`（`format = "embedded-exp-v2"`, `version = 2`），支持 `kind = "verification"`（用例验证）与 `kind = "regression"`（多轮对比回归）。
- 验证层次（`level`）严格限定为 `host`、`simulation`、`board` 三档。`board` 必须提供经核实的 `board_id`、`firmware_commit` 以及 `firmware_sha256` 或 `elf_sha256`；如需限制板内观测范围，在 `allowed_observations` 中显式声明。离线层次不得在结果或报告中宣称实板通过。
- 统一判定枚举（`verdict`）为五态：`pass`、`fail`、`inconclusive`、`blocked`、`not_run`，聚合优先级为 `fail > inconclusive > blocked > not_run > pass`。
  - `fail`：观测有效且判据未通过（真实缺陷或性能退化）。
  - `inconclusive`：证据不足、覆盖缺口、采集断流、工况不一致或单位不符，可按预算触发复测。
  - `blocked`：执行前前置条件或环境能力不满足。
  - `not_run`：未执行或已暂停。

## 证据链、复测与断点续跑

- 每个阶段文件须在 `evidence` 中绑定上游关键文件的 SHA-256，防止篡改或跨实验混用；本地路径禁止越出实验目录。
- 复测必须新建实验目录，在 `experiment.json` 中以 `retest_of` 指向原实验 ID，永久保留首轮失败或证据不足记录。
- 断点续跑（`checkpoint.json` / `task.json`）须核对 `baseline`、`owner`、`revision` 且所有前置 `operations` 均为 `state = "confirmed"` 并附非空 `receipt`；终态未知的硬件操作必须挂起等待人工核实，禁止自动重发。
- 五个 Skill 内各保留一份与 `embedded-skill-specs/scripts/contract_v2.py` 逐字节一致的 `scripts/contract_v2.py` 副本，由规范仓 `scripts/verify.py peers` 守护零漂移。
