# clearml-compute

一条命令把 Quantum ESPRESSO (QE) 的 DFT 计算提交到组里的 GPU 服务器，算完把结果日志取回你的电脑。

**你的 Mac 只负责提交和下载，真正的计算在服务器上跑** —— 你可以关掉笔记本，算完了回来 `fetch` 取结果。

---

## 一次性配置（每台机器做一次）

1. 装 `uv`（Python 包管理器）：https://docs.astral.sh/uv/
2. 在工作目录装好 clearml 客户端：
   ```bash
   uv add clearml
   ```
3. 把管理员发给你的 `~/clearml.conf` 放到 home 目录。**每个人的 key 是独立的**，不要用别人的，也别提交进 git。

`~/clearml.conf` 长这样（地址和 key 由管理员提供）：
```
api {
    web_server: http://你的服务器:8080
    api_server: http://你的服务器:8008
    files_server: http://你的服务器:8081
    credentials {"access_key": "你的key", "secret_key": "你的secret"}
}
```

---

## 怎么用（就三条命令）

先 `cd` 到本 skill 目录，然后：

**① 提交**
```bash
# 单步计算（一个 .in 文件，比如 SCF）
uv run python scripts/submit.py submit my.in -n my-scf

# 多步计算（一个目录，里面放若干 .in + 一个 steps.json）
uv run python scripts/submit.py submit my_calc_dir/ -n lcp-dielectric
```
提交后会打印一个 task id，**记下来**。也可以去 Web UI 看进度（地址在 `~/clearml.conf`）。

**② 查状态**
```bash
uv run python scripts/submit.py status <task_id>     # 看当前状态
uv run python scripts/submit.py recent               # 列最近 10 个任务
```
状态有 `queued`（排队）/ `in_progress`（算着）/ `completed`（成功）/ `failed`（失败）。

**③ 取结果**
```bash
uv run python scripts/submit.py fetch <task_id>                        # 下载第一步输出
uv run python scripts/submit.py fetch <task_id> --artifact step_01_out # 下载第二步输出
uv run python scripts/submit.py check <task_id>                        # 完成则自动下载全部产物
```

---

## 多步目录怎么组织

放若干 `.in` 文件 + 一个 `steps.json`，告诉工具按什么顺序、用什么程序跑。例子（介电计算：先 SCF 算电荷密度，再 ph.x 算介电）：

```
my_dielectric/
├── 01_scf.in
├── 02_ph.in
└── steps.json
```

`steps.json`：
```json
{
  "steps": [
    {"input": "01_scf.in", "binary": "pw.x"},
    {"input": "02_ph.in",  "binary": "ph.x"}
  ]
}
```

- `input` 是目录里的文件名，`binary` 是跑它的 QE 程序（`pw.x` / `ph.x` / `pp.x` / `bands.x` / `dos.x`）。
- 步骤按数组顺序执行。**前一步失败会立刻停下**（后面的步骤依赖前面的产物，继续没意义），已完成步骤的输出仍可下载。
- 完整示例见 `examples/`（silicon_scf 单步 / silicon_dielectric / silicon_bands / silicon_dos / silicon_rho 多步）。

---

## 怎么看结果

`fetch` 下来的每个文件是一步的**完整输出日志**（`step_00_out`、`step_01_out`……）。常见读法：

- **总能量（SCF）**：打开 `step_00_out`，搜 `!    total energy`，那一行就是总能量（单位 Ry）。比如硅约 `-22.82 Ry`。
- **介电常数**：在 ph.x 那步的输出（`step_01_out`）里搜 `Dielectric constant`，张量和高频/静态值都打在日志里。
- **能带 / DOS / 电荷密度**：这些需要看**作图数据**（`.band` / `.dat` / `.xsf` 文件），它们留在服务器容器里，本工具只回传日志。日志能告诉你每步是否成功；需要作图数据时找管理员从服务器取，再用 QE 自带的 `plotband.x`、`dos.x` 或 VESTA 打开。

> 本工具是**哑管道**：负责「提交 → 跑 → 取回日志」，不替你解析数值或画图。数值看日志，作图用对应工具。

---

## （可选）怎么生成 pw.x 的 .in 文件

- 结构建模用 **ASE**（Python 库）：
  ```bash
  uv add ase
  ```
  ```python
  from ase.io import write
  write('x.in', atoms, format='espresso-in')   # 从结构生成 pw.x 输入
  ```
- `ph.x` / `bands.x` / `pp.x` 的 `.in` 一般是 5~10 行手写填空（指定 prefix、要算什么），不需要专门工具，照着 `examples/` 里的改即可。

建模和参数选取超出本工具的范围（属于 DFT 方法本身），需要时请教导师或看 `examples/` 注释。

---

## License

MIT
