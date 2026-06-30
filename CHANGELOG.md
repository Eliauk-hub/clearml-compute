# Changelog

## v2.0.0 — 2026-06-30

重构为「哑管道」架构：一个统一入口 + 一份零解析 runner。
- **统一入口**：`submit <path>` 自适应——文件（.in）= 单步，目录（含 steps.json）= 多步。删除 `submit -i` / `submit -w` / `conv-test` 三套子命令。
- **哑管道 runner**：合并三份模板（runner_template / runner_workflow / runner_conv）为一份 `runner.py`，顺序执行 STEPS、每步上传 `step_NN_out`、零解析。单步 = 单元素 STEPS 的特例。
- **fail-fast 语义**：任一步 returncode != 0 → 上传该步输出 → 中断，已完成步骤产物保留可查。
- **删除**：conv-test（含 ecutrho 强制 ×4 与 ΔE 未除原子数两个算错数的 bug）、全部输出解析器（parse_scf/bands/dos/charge_density/dielectric）、SKILL.md AI 驱动层。
- **新增给人看的 README**：面向同学的一次性配置 + 三条命令 + 结果读法。
- steps.json 简化：删除顶层 `type` 字段与每步 `np`（np 改为 `--np` 全局）。
- 真实服务器验证：硅 SCF（-22.82 Ry）、介电（pw.x→ph.x 衔接，含介电张量）、fail-fast（失败 task + 产物保留）均通过。

## v1.0.0 — 2026-06-27

首次公开发布。已实现 DFT（Quantum ESPRESSO）引擎：
- 单步 SCF 提交、状态查询、异步 check 自动下载产物
- 多步后处理 workflow：能带 / 态密度 / 电荷密度 / 介电性质（DFPT）
- 截断能收敛测试（conv-test）
- 硅算例示例（silicon_scf / bands / dos / rho / dielectric）
