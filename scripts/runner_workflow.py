#!/usr/bin/env python3
"""多步 QE workflow runner 模板 —— 由 submit.py 渲染后注入 ClearML task。

用于能带 / 态密度 / 电荷密度等多步计算(均需先 SCF 再后处理)。
不要在 Mac 上直接跑。submit.py 把 WORKFLOW_STEPS 填入后注入 task.script.diff。

执行机制与 runner_template.py 相同:worker 注入 CLEARML_TASK_ID → 恢复 task → run()。
所有步骤共享 /qe_work/ 和 /qe_work/out/(SCF 的电荷密度/波函数自然传递给后续步骤)。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

os.environ.setdefault("CLEARML_CONFIG_FILE", os.path.expanduser("~/clearml.conf"))

from clearml import Task  # noqa: E402

RY_TO_EV = 13.6057


# ===== TASK CONFIG(由 submit.py 填充,请勿手改)=====
WORKFLOW_STEPS_JSON = r"""__WORKFLOW_STEPS__"""
CALC_TYPE = "__CALC_TYPE__"
TASK_PROJECT = "__TASK_PROJECT__"
TASK_NAME = "__TASK_NAME__"
# ===== END TASK CONFIG =====


def _run_qe(binary: str, input_path: Path, np: int, workdir: Path) -> str:
    """跑一步 QE 程序,返回合并输出。"""
    result = subprocess.run(
        ["mpirun", "--allow-run-as-root", "--oversubscribe", "--bind-to", "none",
         "-np", str(np), binary, "-i", input_path.name],
        capture_output=True, text=True, cwd=str(workdir),
    )
    output = result.stdout + result.stderr
    if result.returncode != 0:
        raise RuntimeError(
            f"{binary} 返回码 {result.returncode}:\n{output[-2000:]}"
        )
    return output


def parse_bands(workdir: Path, step_outputs: list[str], task) -> dict:
    """能带:解析 .band 文件,算带隙(VBM/CBM),上传数据文件。"""
    summary: dict = {}

    band_files = list(workdir.glob("*.band"))
    for bf in band_files:
        task.upload_artifact(name=bf.name, artifact_object=str(bf))
    summary["band_data_files"] = [f.name for f in band_files]

    for bf in band_files:
        text = bf.read_text()
        m_nbnd = re.search(r"nbnd\s*=\s*(\d+)", text)
        m_nks = re.search(r"nks\s*=\s*(\d+)", text)
        if not (m_nbnd and m_nks):
            summary["note"] = "无法解析 nbnd/nks"
            break
        nbnd = int(m_nbnd.group(1))
        nks = int(m_nks.group(1))
        summary["nbnd"] = nbnd
        summary["nks"] = nks

        # 解析能量:每个 k 点 = 坐标行(3 值) + 能量行(每行最多 6 值,单位 eV)
        lines = text.splitlines()[1:]  # 跳过 &plot 行
        all_bands: list[list[float]] = [[] for _ in range(nbnd)]
        idx, nks_done = 0, 0
        while idx < len(lines) and nks_done < nks:
            vals = lines[idx].split()
            if len(vals) == 3:  # k 点坐标行
                idx += 1
                energies: list[float] = []
                while len(energies) < nbnd and idx < len(lines):
                    try:
                        energies.extend(float(v) for v in lines[idx].split())
                        idx += 1
                    except ValueError:
                        break
                if len(energies) == nbnd:
                    for i in range(nbnd):
                        all_bands[i].append(energies[i])
                    nks_done += 1
            else:
                idx += 1

        if nks_done == 0:
            summary["note"] = ".band 能量解析失败"
            break

        # 从 SCF 输出获取电子数,算占据带数
        nelect = None
        for out in step_outputs:
            m = re.search(r"number of electrons\s*=\s*([\d.]+)", out)
            if m:
                nelect = float(m.group(1))
                break
        if nelect is None:
            summary["note"] = "未找到电子数,无法确定占据带数"
            break

        nbnd_occ = int(round(nelect / 2))
        vbm = max(max(all_bands[i]) for i in range(nbnd_occ))
        cbm = min(all_bands[nbnd_occ])
        gap = cbm - vbm
        summary["VBM_eV"] = round(vbm, 4)
        summary["CBM_eV"] = round(cbm, 4)
        summary["band_gap_eV"] = round(gap, 4)
        vbm_k = max(range(nks_done), key=lambda k: max(all_bands[i][k] for i in range(nbnd_occ)))
        cbm_k = min(range(nks_done), key=lambda k: all_bands[nbnd_occ][k])
        summary["gap_type"] = "direct" if vbm_k == cbm_k else "indirect"
        break

    task.get_logger().report_text(f"📊 能带结果:{summary}")
    for k, v in summary.items():
        if isinstance(v, (int, float)):
            task.get_logger().report_scalar("能带", k, v, iteration=0)
    return summary


def parse_dos(workdir: Path, step_outputs: list[str], task) -> dict:
    """态密度:上传 .dat 文件。"""
    summary = {}
    for pattern in ("*.dos", "*.dat"):
        for f in workdir.glob(pattern):
            task.upload_artifact(name=f.name, artifact_object=str(f))
            summary.setdefault("dos_files", []).append(f.name)
    if not summary:
        summary["note"] = "未找到 DOS 数据文件,请检查 dos.out"
    task.get_logger().report_text(f"📊 DOS 结果:{summary}")
    return summary


def parse_charge_density(workdir: Path, step_outputs: list[str], task) -> dict:
    """电荷密度:pp.x 输出 .xsf 文件,上传。"""
    summary = {}
    for pattern in ("*.xsf", "*.cube"):
        for f in workdir.glob(pattern):
            task.upload_artifact(name=f.name, artifact_object=str(f))
            summary.setdefault("density_files", []).append(f.name)
    if not summary:
        summary["note"] = "未找到电荷密度文件(.xsf/.cube),请检查 pp.out"
    task.get_logger().report_text(f"📊 电荷密度结果:{summary}")
    return summary


def parse_dielectric(workdir: Path, step_outputs: list[str], task) -> dict:
    """介电性质(ph.x DFPT):解析介电张量和玻恩有效电荷。

    核心指标(低介电材料设计的关键):
    - ε∞(电子介电常数,高频)——非极性材料只有这个
    - ε(0)(静态介电常数 = 电子+离子)——极性材料才有,ε(0)>ε∞
    - 玻恩有效电荷 Z*(离子极化能力)
    """
    summary: dict = {}
    ph_output = step_outputs[-1] if step_outputs else ""

    # ph.x 输出 "Dielectric constant in cartesian axis"(注意:单数 axis)
    # 后跟 3 行括号张量。抓所有这种块。
    tensor_lines = re.findall(
        r"Dielectric constant in cartesian axis\s*\n\s*\n"
        r"\s*\(\s*([\d.\-+E]+)\s+([\d.\-+E]+)\s+([\d.\-+E]+)\s*\)\n"
        r"\s*\(\s*([\d.\-+E]+)\s+([\d.\-+E]+)\s+([\d.\-+E]+)\s*\)\n"
        r"\s*\(\s*([\d.\-+E]+)\s+([\d.\-+E]+)\s+([\d.\-+E]+)\s*\)",
        ph_output,
    )
    # 去重(硅等会重复输出 asr 前后的相同值)
    tensors: list[list[list[float]]] = []
    for grp in tensor_lines:
        vals = [float(x) for x in grp]
        mat = [vals[0:3], vals[3:6], vals[6:9]]
        if mat not in tensors:
            tensors.append(mat)

    if tensors:
        # 第一个唯一张量 = 电子介电常数 ε∞
        t_inf = tensors[0]
        summary["epsilon_inf"] = [round(t_inf[i][i], 4) for i in range(3)]
        summary["epsilon_inf_avg"] = round(sum(t_inf[i][i] for i in range(3)) / 3, 4)

        if len(tensors) > 1:
            # 第二个不同张量 = 静态介电常数 ε(0)(极性材料)
            t0 = tensors[-1]
            summary["epsilon_0"] = [round(t0[i][i], 4) for i in range(3)]
            summary["epsilon_0_avg"] = round(sum(t0[i][i] for i in range(3)) / 3, 4)
            summary["epsilon_ionic_avg"] = round(
                summary["epsilon_0_avg"] - summary["epsilon_inf_avg"], 4
            )
        else:
            summary["epsilon_0_avg"] = None
            summary["note"] = "仅电子介电常数 ε∞(非极性/无 IR 活性声子,如 Si)"

    # 玻恩有效电荷:取 "with asr applied" 后的最终值
    asr_section = ph_output.split("with asr applied")
    if len(asr_section) > 1:
        z_vals = re.findall(r"Mean Z\*:\s*([-+]?\d+\.\d+)", asr_section[1][:2000])
        if z_vals:
            summary["born_charges_mean"] = [float(z) for z in z_vals]

    if not tensors:
        summary["note"] = "未解析到介电张量,检查 ph.x 是否设了 epsil=.true. 且 q=0"

    task.get_logger().report_text(f"📊 介电结果:{summary}")
    for k, v in summary.items():
        if isinstance(v, (int, float)):
            task.get_logger().report_scalar("介电", k, v, iteration=0)
    return summary


PARSERS = {
    "bands": parse_bands,
    "dos": parse_dos,
    "charge_density": parse_charge_density,
    "dielectric": parse_dielectric,
}


def run() -> None:
    """服务器 worker 在 qe-gpu:7.5 容器里执行。"""
    steps = json.loads(WORKFLOW_STEPS_JSON)
    workdir = Path("/qe_work")
    workdir.mkdir(parents=True, exist_ok=True)

    task = Task.current_task()
    task.connect(
        {"calc_type": CALC_TYPE, "num_steps": len(steps)},
        name="qe_workflow",
    )

    step_outputs: list[str] = []
    for i, step in enumerate(steps):
        binary = step["binary"]
        np = step.get("np", 1)
        input_text = step["input"]

        infile = workdir / f"step_{i:02d}.in"
        infile.write_text(input_text)
        task.get_logger().report_text(
            f"==> [{i+1}/{len(steps)}] mpirun -np {np} {binary} -i {infile.name}"
        )

        output = _run_qe(binary, infile, np, workdir)
        outfile = workdir / f"step_{i:02d}.out"
        outfile.write_text(output)
        step_outputs.append(output)
        task.upload_artifact(name=f"step_{i:02d}_out", artifact_object=str(outfile))

    parser = PARSERS.get(CALC_TYPE)
    if parser:
        summary = parser(workdir, step_outputs, task)
        print(f"\n{'='*50}\n  {CALC_TYPE} 完成:{summary}\n{'='*50}\n")
    else:
        task.get_logger().report_text(f"⚠️  无 {CALC_TYPE} 解析器,产物已上传")


if __name__ == "__main__":
    Task.init(
        project_name=TASK_PROJECT,
        task_name=TASK_NAME,
        task_type=Task.TaskTypes.training,
    )
    run()
