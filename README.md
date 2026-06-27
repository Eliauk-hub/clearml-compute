# clearml-compute

把 Quantum ESPRESSO (QE) 的 DFT 计算任务提交到 **你自己的 ClearML 服务器**，异步追踪状态并取回结果。当前已实现 DFT 引擎（SCF / 能带 / 态密度 / 电荷密度 / 介电性质 / 截断能收敛测试）；MD/ML 引擎为后续规划。

> 这是一个 [agent skill](https://skills.sh/)。由 AI 助手读取 SKILL.md 后代你执行 CLI，不懂命令行的科研同学说人话即可驱动。

## 前置条件

1. **一台 ClearML 服务器**（自建或他人提供）+ 一个在线 worker。ClearML 开源服务端见 https://github.com/allegroai/clearml-server
2. 服务器上要有 QE 计算镜像（本项目用 `qe-gpu:7.5`；你也可自己构建 QE 镜像，worker 在 `--docker` 模式拉起它）。
3. 本机装好 `uv`（https://docs.astral.sh/uv/）。
4. `~/clearml.conf`：指向**你的** ClearML 服务器 + 你的 API key。模板见下方。

`~/clearml.conf` 模板（替换为你自己的服务器地址和凭据）：
```
api {
    web_server: http://你的服务器:8080
    api_server: http://你的服务器:8008
    files_server: http://你的服务器:8081
    credentials {"access_key": "你的key", "secret_key": "你的secret"}
}
sdk {
}
```

## 安装

```bash
npx skills add MingfengHong/clearml-compute -g -y
```

更新到最新版：`npx skills update`

## 快速开始

装好后，直接对 AI 助手说："帮我提交 `examples/silicon_scf.in` 跑个 SCF，任务名 silicon-test"。助手会读 SKILL.md 用 CLI 完成。

也可手动跑 CLI：
```bash
cd <skill 安装目录>
uv sync
uv run python scripts/submit.py submit -i examples/silicon_scf.in -n silicon-test
uv run python scripts/submit.py check <返回的 task id>
```

完整能力与工作流见 [`SKILL.md`](./SKILL.md)。

## 维护

独立仓库 `~/Desktop/skills/clearml-compute/` 是发布唯一来源。改 skill 就在这改，bump 版本再 `git push`，别人 `npx skills update` 拿到新版。

发布新版本的固定动作：
1. 在独立仓库改代码/文档。
2. 改 `pyproject.toml` 的 `version`（如 `1.0.0`→`1.1.0`）+ `CHANGELOG.md` 顶部加一节 `## vX.Y.Z — 日期` 列改动。
3. `git add . && git commit -m "vX.Y.Z: ..."` → `git tag -a vX.Y.Z -m "vX.Y.Z"` → `git push && git push origin vX.Y.Z`。
4. 用户侧 `npx skills update` 即得新版。

## License

MIT
