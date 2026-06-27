# Changelog

## v1.0.0 — 2026-06-27

首次公开发布。已实现 DFT（Quantum ESPRESSO）引擎：
- 单步 SCF 提交、状态查询、异步 check 自动下载产物
- 多步后处理 workflow：能带 / 态密度 / 电荷密度 / 介电性质（DFPT）
- 截断能收敛测试（conv-test）
- 硅算例示例（silicon_scf / bands / dos / rho / dielectric）
