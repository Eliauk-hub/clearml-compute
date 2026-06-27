#!/usr/bin/env python3
"""通用 QE runner 模板 —— 由 submit.py 渲染后注入 ClearML task。

不要在 Mac 上直接跑本文件。submit.py 读取本模板、填入下方 TASK CONFIG 块、
把渲染后的整份源码作为 literal script 注入 task(script.diff),再 enqueue 到
default 队列。服务器 worker 拉起 qe-gpu:7.5 容器执行本文件:

    Task.init 检测到 worker 注入的 CLEARML_TASK_ID → 恢复该 task → 调 run()

这与 qe-silicon/run_silicon_scf.py 的执行机制完全一致(已验证)。
新增计算类型(relax/bands/dos...):在 PARSERS 注册一个解析函数即可。
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

os.environ.setdefault("CLEARML_CONFIG_FILE", os.path.expanduser("~/clearml.conf"))

from clearml import Task  # noqa: E402


# ===== TASK CONFIG(由 submit.py 填充,请勿手改)=====
QE_INPUT = r"""__QE_INPUT__"""
QE_BINARY = "__QE_BINARY__"
MPI_NP = __MPI_NP__
CALC_TYPE = "__CALC_TYPE__"
TASK_PROJECT = "__TASK_PROJECT__"
TASK_NAME = "__TASK_NAME__"
# ===== END TASK CONFIG =====

RY_TO_EV = 13.6057


def parse_scf(output: str, task) -> dict:
    """SCF:解析总能量并上报。"""
    energy = None
    for line in output.splitlines():
        if "!" in line and "total energy" in line:
            m = re.search(r"=\s*([-+]?\d*\.?\d+)", line)
            if m:
                energy = float(m.group(1))
                break
    if energy is None:
        task.get_logger().report_text(f"❌ SCF 未解析到总能量:\n{output[-1500:]}")
        raise RuntimeError("SCF 未解析到总能量")
    task.get_logger().report_scalar("总能量", "total_energy_Ry", energy, iteration=0)
    task.get_logger().report_text(
        f"✅ 总能量 = {energy:.6f} Ry = {energy * RY_TO_EV:.4f} eV"
    )
    return {"total_energy_Ry": energy, "total_energy_eV": energy * RY_TO_EV}


# 计算类型 → 解析器。新增类型在此注册,run() 自动分发。
PARSERS = {"scf": parse_scf}


def run() -> None:
    """服务器 worker 在 qe-gpu:7.5 容器里执行。"""
    workdir = Path("/qe_work")
    workdir.mkdir(parents=True, exist_ok=True)
    infile = workdir / "qe.in"
    infile.write_text(QE_INPUT)

    task = Task.current_task()
    task.connect(
        {"qe_binary": QE_BINARY, "mpi_np": MPI_NP, "calc_type": CALC_TYPE},
        name="qe_run",
    )
    task.get_logger().report_text(
        f"==> mpirun -np {MPI_NP} {QE_BINARY} -i qe.in  [{CALC_TYPE}]"
    )

    result = subprocess.run(
        ["mpirun", "--allow-run-as-root", "--oversubscribe", "--bind-to", "none",
         "-np", str(MPI_NP), QE_BINARY, "-i", "qe.in"],
        capture_output=True, text=True, cwd=str(workdir),
    )
    output = result.stdout + result.stderr
    outfile = workdir / "qe.out"
    outfile.write_text(output)
    task.upload_artifact(name="qe_output", artifact_object=str(outfile))

    parser = PARSERS.get(CALC_TYPE)
    if parser is None:
        task.get_logger().report_text(
            f"⚠️  无 {CALC_TYPE} 解析器,仅上传原始输出(qe.out artifact)"
        )
        return
    summary = parser(output, task)
    print(f"\n{'=' * 50}\n  {CALC_TYPE} 完成:{summary}\n{'=' * 50}\n")


if __name__ == "__main__":
    # worker 已通过 CLEARML_TASK_ID 指向 submit.py 创建的 task,init 即恢复。
    Task.init(
        project_name=TASK_PROJECT,
        task_name=TASK_NAME,
        task_type=Task.TaskTypes.training,
    )
    run()
