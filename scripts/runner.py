#!/usr/bin/env python3
"""统一 QE runner 哑管道 —— 顺序执行 STEPS,每步上传 qe.out,零解析。

由 submit.py 渲染占位符后注入 ClearML task(script.diff),不在 Mac 上直接跑。
服务器 worker 拉起 qe-gpu:7.5 容器执行本文件:Task.init 检测 worker 注入的
CLEARML_TASK_ID → 恢复该 task → 调 run()。

设计:单步与多步内部统一为 STEPS 数组,单步 = 只有一个元素的 STEPS。
任一步 returncode != 0 → 上传该步输出 → raise(后续步依赖前步产物,继续无意义)。
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

os.environ.setdefault("CLEARML_CONFIG_FILE", os.path.expanduser("~/clearml.conf"))

from clearml import Task  # noqa: E402

# ===== TASK CONFIG(submit.py 填充,勿手改)=====
STEPS_JSON = r"""__STEPS_JSON__"""      # [{input, binary}] 已注入 .in 全文
MPI_NP = __MPI_NP__
TASK_PROJECT = "__TASK_PROJECT__"
TASK_NAME = "__TASK_NAME__"
# ===== END TASK CONFIG =====


def _run_qe(binary: str, input_path: Path, np: int, workdir: Path) -> tuple[str, int]:
    """跑一步 QE,返回(合并输出, returncode)。returncode != 0 由调用方处理。"""
    result = subprocess.run(
        ["mpirun", "--allow-run-as-root", "--oversubscribe", "--bind-to", "none",
         "-np", str(np), binary, "-i", input_path.name],
        capture_output=True, text=True, cwd=str(workdir),
    )
    return result.stdout + result.stderr, result.returncode


def run() -> None:
    """服务器 worker 在 qe-gpu:7.5 容器里执行:顺序跑 STEPS,每步上传 qe.out。"""
    steps = json.loads(STEPS_JSON)
    workdir = Path("/qe_work")
    workdir.mkdir(parents=True, exist_ok=True)

    task = Task.current_task()
    task.connect({"num_steps": len(steps), "mpi_np": MPI_NP}, name="qe_run")

    for i, step in enumerate(steps):
        binary = step["binary"]
        infile = workdir / f"step_{i:02d}.in"
        infile.write_text(step["input"])
        task.get_logger().report_text(
            f"==> [{i+1}/{len(steps)}] mpirun -np {MPI_NP} {binary} -i {infile.name}"
        )
        output, rc = _run_qe(binary, infile, MPI_NP, workdir)
        outfile = workdir / f"step_{i:02d}.out"
        outfile.write_text(output)
        task.upload_artifact(name=f"step_{i:02d}_out", artifact_object=str(outfile))
        if rc != 0:
            task.get_logger().report_text(
                f"❌ 步骤 {i+1} {binary} 失败(returncode={rc}),中断。"
                f"前面已完成步骤的输出已上传。"
            )
            raise RuntimeError(
                f"{binary} 步骤 {i+1} returncode={rc}:\n{output[-2000:]}"
            )


if __name__ == "__main__":
    Task.init(
        project_name=TASK_PROJECT,
        task_name=TASK_NAME,
        task_type=Task.TaskTypes.training,
    )
    run()
