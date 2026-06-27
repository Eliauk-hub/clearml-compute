#!/usr/bin/env python3
"""ecutwfc 收敛测试 runner 模板 —— 由 submit.py 渲染后注入 ClearML task。

对一个晶体结构,扫描一系列平面波截断能(ecutwfc),每个值跑一次 SCF,
上报总能量收敛曲线。这是 DFT 参数标定的标准第一步。

设计:从基础 .in 读取结构和参数,替换 ecutwfc 为扫描值列表中的每一个,
逐个跑 SCF,把每个 ecut → 总能量 作为 ClearML scalar 上报(iteration=ecut 索引)。
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

os.environ.setdefault("CLEARML_CONFIG_FILE", os.path.expanduser("~/clearml.conf"))

from clearml import Task  # noqa: E402

RY_TO_EV = 13.6057


# ===== TASK CONFIG(由 submit.py 填充,请勿手改)=====
BASE_INPUT = r"""__BASE_INPUT__"""
ECUT_LIST_JSON = r"""__ECUT_LIST__"""
TASK_PROJECT = "__TASK_PROJECT__"
TASK_NAME = "__TASK_NAME__"
# ===== END TASK CONFIG =====


def _run_scf(input_text: str, ecut: float, np: int, workdir: Path) -> str:
    """替换 ecutwfc 后跑一次 SCF,返回输出。"""
    # 替换 ecutwfc 值(同时按 4 倍关系更新 ecutrho,除非已显式设)
    text = re.sub(
        r"(ecutwfc\s*=\s*)[\d.]+", rf"\g<1>{ecut}", BASE_INPUT
    )
    # 如果原 .in 有 ecutrho,按 4 倍关系更新(适合 norm-conserving / PAW)
    has_ecutrho = "ecutrho" in text
    if has_ecutrho:
        text = re.sub(
            r"(ecutrho\s*=\s*)[\d.]+", rf"\g<1>{ecut * 4}", text
        )

    infile = workdir / "scf.in"
    infile.write_text(text)

    result = subprocess.run(
        ["mpirun", "--allow-run-as-root", "--oversubscribe", "--bind-to", "none",
         "-np", str(np), "pw.x", "-i", "scf.in"],
        capture_output=True, text=True, cwd=str(workdir),
    )
    output = result.stdout + result.stderr
    return output


def parse_total_energy(output: str) -> float | None:
    """从 SCF 输出解析最后的 ! total energy(Ry)。"""
    energy = None
    for line in output.splitlines():
        if "!" in line and "total energy" in line:
            m = re.search(r"=\s*([-+]?\d*\.?\d+)", line)
            if m:
                energy = float(m.group(1))
    return energy


def run() -> None:
    """服务器 worker 在 qe-gpu:7.5 容器里执行。"""
    import json
    ecut_list = json.loads(ECUT_LIST_JSON)

    workdir = Path("/qe_work")
    workdir.mkdir(parents=True, exist_ok=True)

    task = Task.current_task()
    task.connect(
        {"num_ecut_points": len(ecut_list), "ecut_range": f"{min(ecut_list)}-{max(ecut_list)} Ry"},
        name="conv_test",
    )
    task.get_logger().report_text(
        f"==> ecutwfc 收敛测试:{len(ecut_list)} 个点 {ecut_list} Ry"
    )

    results: list[dict] = []
    for i, ecut in enumerate(ecut_list):
        task.get_logger().report_text(f"  [{i+1}/{len(ecut_list)}] ecutwfc={ecut} Ry ...")
        # 每个 ecut 用独立的 outdir,避免电荷密度冲突
        import shutil
        out_dir = workdir / "out"
        if out_dir.exists():
            shutil.rmtree(out_dir)

        output = _run_scf(BASE_INPUT, ecut, 1, workdir)
        energy = parse_total_energy(output)

        if energy is not None:
            task.get_logger().report_scalar(
                "总能量收敛", "total_energy_Ry", energy, iteration=ecut
            )
            task.get_logger().report_scalar(
                "总能量收敛", "total_energy_eV", energy * RY_TO_EV, iteration=ecut
            )
            results.append({"ecutwfc": ecut, "energy_Ry": energy, "energy_eV": energy * RY_TO_EV})
            task.get_logger().report_text(
                f"    → 总能量 = {energy:.6f} Ry ({energy * RY_TO_EV:.4f} eV)"
            )
        else:
            task.get_logger().report_text(f"    ❌ ecutwfc={ecut} 解析失败")
            results.append({"ecutwfc": ecut, "energy_Ry": None})

    # 收敛分析:相邻点的能量差
    task.get_logger().report_text("\n=== 收敛分析 ===")
    valid = [r for r in results if r["energy_Ry"] is not None]
    for j in range(1, len(valid)):
        de = valid[j]["energy_Ry"] - valid[j-1]["energy_Ry"]
        de_mev = abs(de) * RY_TO_EV * 1000
        converged = "✅ 收敛" if de_mev < 1 else "❌ 未收敛"
        task.get_logger().report_text(
            f"  ecut {valid[j-1]['ecutwfc']}→{valid[j]['ecutwfc']} Ry: "
            f"ΔE = {de:.6f} Ry ({de_mev:.2f} meV/atom) {converged}"
        )

    # 保存完整结果为 artifact
    result_json = json.dumps(results, ensure_ascii=False, indent=2)
    result_file = workdir / "conv_results.json"
    result_file.write_text(result_json)
    task.upload_artifact(name="conv_results", artifact_object=str(result_file))

    print(f"\n{'='*50}")
    print(f"  收敛测试完成:{len(valid)}/{len(ecut_list)} 个点成功")
    print(f"  能量范围:{valid[-1]['energy_Ry']:.6f} ~ {valid[0]['energy_Ry']:.6f} Ry")
    print(f"  详细结果见 conv_results artifact")
    print(f"{'='*50}\n")


if __name__ == "__main__":
    Task.init(
        project_name=TASK_PROJECT,
        task_name=TASK_NAME,
        task_type=Task.TaskTypes.training,
    )
    run()
