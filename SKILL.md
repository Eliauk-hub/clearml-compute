---
name: clearml-compute
description: 提交和追踪 Quantum ESPRESSO DFT 量子计算任务到 ClearML 服务器并取回结果。当用户说"提交计算"、"跑个 SCF"、"算完没"、"算例状态"、"下载结果"、"帮我提交这个 .in 文件"、"用服务器算 DFT"、"提交 DFT 算例"、"跑个算例"、"任务跑完了吗"、"取结果"、"最近有什么任务"、"算例跑得怎么样了"、"这个任务还在排队吗"、"算个能带"、"算带隙"、"算态密度"、"算 DOS"、"电荷密度"、"介电常数"、"算介电"、"低介电"、"玻恩有效电荷"、"算截断能"、"收敛测试"、"ecutwfc"、"参数标定"、"怎么选截断能"、"查一下算完没"、"结果下载了吗",或者提供一个 QE .in 输入文件让你提交,或者想知道某个计算结果时使用。覆盖提交、查状态、下载产物、列任务、能带/态密度/电荷密度后处理、介电性质计算(DFPT)、截断能收敛测试。不懂计算机的科研同学通过自然语言驱动,不必碰命令行。
---

# ClearML 计算任务工具

把 Quantum ESPRESSO(QE)的 DFT 计算任务提交到 ClearML 服务器(你的 GPU 服务器),追踪状态并取回结果。同学只需说人话,你(助手)用本 skill 封装的 CLI 完成全部操作。

**定位:**本 skill 提交计算任务到 ClearML 服务器;当前已实现 DFT(Quantum ESPRESSO)引擎,MD/ML 引擎为后续规划。

## 背景:这套系统怎么跑的

```
同学的 .in 文件
    │  (你用 submit 命令提交)
    ▼
ClearML default 队列  ──►  服务器 worker 自动接单
    │                              │
    │                              ▼ 拉起 qe-gpu:7.5 容器(GPU 直通)
    │                              ▼ pw.x 跑 SCF
    │                              ▼ 结果上传到 ClearML(scalar + qe.out 产物)
    │  (你用 status / fetch 取回)
    ▼
展示给同学:总能量、收敛情况、产物下载
```

**关键事实(用来回答同学的常见疑问):**
- 简单 SCF 通常 5~30 秒就跑完;复杂算例(大体系、高精度)可能几分钟到几小时
- 任务跑在服务器 GPU 上,**同学自己的电脑不参与计算**,关机也不影响
- 提交后立刻会拿到一个 task id(形如 `42ad0abc...`),凭它查状态/取结果

## 运行前提

本 skill 调用的 CLI 位于本地工作区:`skills/clearml-compute/scripts/submit.py`。运行需要:
- `uv`(包管理,本机已装)
- `~/clearml.conf`(ClearML 凭据,已配置)
- 服务器 ClearML 栈 + worker 在线

**全部命令都用 `uv run python <CLI路径> ...` 形式调用,不要用裸 `python`。**

## 命令速查

设 `CLI = uv run python skills/clearml-compute/scripts/submit.py`(下文用 `CLI` 代指)。

| 用户意图 | 命令 |
|---|---|
| 提交一个 `.in` 文件跑计算(单步 SCF) | `CLI submit -i <文件.in> -n <任务名>` |
| 算能带 / 态密度 / 电荷密度 / 介电性质(多步后处理) | `CLI submit -w <算例目录> -n <任务名>` |
| 算截断能(参数标定,先做这步) | `CLI conv-test -i <基础.in> -n <任务名> [--ecut 20,25,30,40]` |
| 查某个任务算完没、结果多少 | `CLI status <task_id>` |
| 下载任务结果文件到本地 | `CLI fetch <task_id> [--artifact 名] [--out 路径]` |
| 查状态,若完成自动下载全部产物 | `CLI check <task_id>` |
| 列最近的任务 | `CLI recent [--limit 10]` |

## 工作流

### A. 提交算例(submit)

触发:同学给你一个 `.in` 文件(或让你"跑个计算"),或描述要算什么。

**你必须从同学那里确认这两样,缺一不可:**
1. **`.in` 文件**:QE 输入文件。如果同学只给了 CIF(晶体结构),要提醒:**CIF 不是 .in** —— CIF 只有原子位置,没有计算参数(截断能、K 点等);必须先转成 .in 才能提交。转换需要 BURAI/VESTA 或你来帮忙,不在本 skill 范围内。
2. **任务名**:一个简短的名字,比如 `silicon-scf`、`lcp-relax-test`。

**命令:**
```bash
uv run python skills/clearml-compute/scripts/submit.py submit \
    -i <文件路径.in> \
    -n <任务名>
```

提交后**立刻记下返回的 task id**(形如 `✅ Task <id> 已创建`),后续查状态/取结果全靠它。主动告诉同学这个 id。

可选参数:
- `--np 4`:用 4 个 MPI 进程(默认 1;大体系可加速)
- `--tags qe-7.5,silicon,测试`:打标签
- `--binary ph.x`:换 QE 程序(默认 `pw.x`,即 SCF)
- `--dry-run`:只检查不真提交(不确定文件对不对时用)

**提交后默认行为:** 给同学确认信息 —— task id、队列、Web UI 链接(地址见 ~/clearml.conf 的 web_server,项目默认 DFT)。可主动提议"要不要我过一会儿帮你查状态"。

### B. 查状态(status)

触发:同学问"算完没"、"跑得怎么样了"、"还在排队吗"。

```bash
uv run python skills/clearml-compute/scripts/submit.py status <task_id>
```

**状态含义(讲给同学听):**

| status | 含义 | 你该做什么 |
|---|---|---|
| `queued` | 在排队等 worker | 告诉同学"排队中,稍等" |
| `in_progress` | 正在算 | 告诉同学"还在算,简单算例通常几十秒" |
| `completed` | 算完成功 | **展示结果**(总能量等),提议下载产物 |
| `failed` | 失败 | 别糊弄 —— 用 `fetch` 把 `qe.out` 下载下来读错误信息,如实告诉同学 |
| `stopped` | 被手动停了 | 问同学是不是自己停的 |

**计算类型自动推断:** 命令会从 `.in` 里的 `calculation = 'xxx'` 自动判断(scf/relax/vc-relax 等)。SCF 必有「总能量」;其他类型的解析可能不全(只上传原始 `qe.out`),如实说明。

### C. 取结果(fetch)

触发:同学说"下载结果"、"看看输出文件"、"把 qe.out 给我"。

```bash
uv run python skills/clearml-compute/scripts/submit.py fetch <task_id> --out <本地保存路径>
```

默认下载 `qe_output`(即 `qe.out`,包含全部原始输出)。SCF 的总能量、收敛过程、力、应力都在里面。下载后**主动打开给同学看关键行**,或用 Python/ASE 解析提取数据。下载后处理产物(能带 `.band`、DOS `.dos`、电荷密度 `.xsf`)用 `--artifact <名字>` 指定;默认产物名 `qe_output`。能带/态密度/电荷密度的**计算**见工作流 E。

### D. 列任务(recent)

触发:同学问"最近跑了什么"、"我有哪些任务"。

```bash
uv run python skills/clearml-compute/scripts/submit.py recent --limit 10
```

展示列表(状态/任务名/id/创建时间)。同学指哪个,你就用它的 id 去 `status` 或 `fetch`。
### E. 能带 / 态密度 / 电荷密度 / 介电性质(workflow 多步后处理)

触发:同学说"算个能带"、"算带隙"、"算态密度"、"算 DOS"、"电荷密度"、"算介电"、"介电常数"、"玻恩有效电荷"。

这三类都是**多步计算**(先 SCF 算电荷密度,再做后处理),需要一个**算例目录**(含 `steps.json` + 若干 `.in`)。现有示例在 `skills/clearml-compute/examples/`:`silicon_bands/`(能带)、`silicon_dos/`(态密度)、`silicon_rho/`(电荷密度)、`silicon_dielectric/`(介电性质)。

```bash
uv run python skills/clearml-compute/scripts/submit.py submit \
    -w <算例目录> \
    -n <任务名>
```

**结果会自动解析:**
- 能带 → 上报 `band_gap_eV`、`VBM/CBM_eV`、`gap_type`(direct/indirect);产物 `.band` 文件
- 态密度 → 上传 `.dos` 文件(含 Fermi 能级)
- 电荷密度 → 上传 `.xsf` 文件(VESTA 可打开看电子云)
- 介电 → `epsilon_inf_avg`(ε∞)、`epsilon_0_avg`(ε(0) 极性材料)、`born_charges_mean`、`epsilon_ionic_avg`(离子贡献,低介电设计关键)。极性材料 ε(0)>ε∞;非极性(如 Si)仅 ε∞。

**关键提醒:后处理基于一个已收敛的结构。** 如果同学还没做过截断能收敛测试或结构优化,先建议做 `conv-test` 和 `relax`,否则能带/带隙结果不可信。

### F. 截断能收敛测试(conv-test,参数标定第一步)

触发:同学说"算截断能"、"收敛测试"、"ecutwfc 怎么选"、"参数标定"。**这是任何新材料 DFT 计算的第一步。**

```bash
uv run python skills/clearml-compute/scripts/submit.py conv-test \
    -i <基础.in> \
    -n <任务名> \
    --ecut 20,25,30,35,40
```

命令会用一系列截断能(默认 20,25,30,35,40 Ry)各跑一次 SCF,上报总能量收敛曲线。完成后看 `conv_results` artifact 或 `status`:当相邻两个截断能的总能量差 < 1~2 meV/atom 时,认为已收敛。

**怎么给同学讲结果:** 把能量-截断能曲线摆出来,指出收敛点(例如"30 Ry 时能量变化已 <1 meV,选 30 Ry 够了")。然后建议用这个截断能去做正式 SCF / 后处理计算。

**ecutrho 会自动按 4 倍 ecutwfc 更新**(适合 norm-conserving/PAW 赝势)。

### G. 异步查看结果(check)

触发:同学问"算完没"、"结果下载了吗"、"查一下算完没"。

**标准流程是异步的:提交后命令立即返回 task id,不阻塞等待。** 之后再次运行本 skill,用 `check` 查进度:

```bash
uv run python skills/clearml-compute/scripts/submit.py check <task_id>
```

- **未完成**(queued/in_progress):只报当前状态,打印"⏳ 还在计算中,稍后再运行 check 查看进度",不创建任何目录。
- **已完成**(completed):自动把全部产物下载到 `results/<task_id>/`,并打印关键结果(总能量 / 带隙 / 介电常数等)和下载路径。

本 skill **没有同步阻塞等待模式**;想取结果就用 `check`(或 `status` 看状态 + `fetch` 单独下载)。

## 常见错误处理

| 情况 | 处理 |
|---|---|
| 同学给的是 CIF 不是 `.in` | **别硬提交**。说明"CIF 只是结构,没有计算参数,需要先转成 .in",问要不要帮忙转 |
| `submit` 报「输入文件不存在」 | 检查路径,同学可能用了相对路径或文件名打错 |
| `status` 长时间停在 `queued` | 可能 worker 离线。确认服务器 worker 在线(在服务器上跑 clearml-agent list) |
| `status` 显示 `failed` | 必下载 `qe.out` 读错误,常见:截断能太低、赝势文件名错、原子坐标格式错。把错误如实翻译给同学 |
| `fetch` 报「没有产物」 | 任务可能还没跑完,或没到上传产物那一步。先 `status` 确认是 `completed` |
| 提交时凭据报错(401 等) | `~/clearml.conf` 的 key 失效了。提醒管理员(通常是你)更新 |

## 不要做

- **不要替同学编造 `.in` 内容** —— DFT 计算参数(截断能、K 点、赝势)是物理/化学判断,不是你能猜的。同学给什么你提交什么;参数不靠谱要提醒,但不要擅自改。
- **不要对失败的任务假装成功** —— `failed` 就如实说失败,把 `qe.out` 错误信息摆出来。
- **不要把 task id 当作结果** —— 同学要的是总能量/产物,不是一串 hash。`completed` 时要展示实际数值。
- **不要碰 MD/ML** —— 本 skill 覆盖 DFT(SCF、能带、态密度、电荷密度、介电性质、截断能收敛测试)。同学要算分子动力学、机器学习,如实说"这个 skill 还没覆盖,需要另外做"。

## 环境位置(调试用)

- CLI 脚本:本地工作区 `skills/clearml-compute/scripts/submit.py`(子命令:submit/status/fetch/recent/conv-test)
- runner 模板(不要手改):`runner_template.py`(单步 SCF)、`runner_workflow.py`(多步后处理)、`runner_conv.py`(收敛测试)
- 算例示例:`skills/clearml-compute/examples/silicon_scf.in`(单步)、`silicon_bands/`(能带)、`silicon_dos/`(态密度)、`silicon_rho/`(电荷密度)、`silicon_dielectric/`(介电性质)
- ClearML 凭据:`~/clearml.conf`
- Web UI:地址见 ~/clearml.conf 的 web_server(项目默认 DFT)
- 服务器:你的 ClearML 服务器(地址在 ~/clearml.conf),worker 在线即可
