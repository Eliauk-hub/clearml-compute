#!/usr/bin/env python3
"""ClearML QE DFT 任务工具(提交/查状态/取结果/列任务)。

子命令:
  submit   提交一个 QE .in 文件为 ClearML task
  status   查任务状态和关键结果(总能量等)
  fetch    下载任务产物(qe.out 等)到本地
  recent   列最近任务

机制(绕过无 git repo 限制):
  submit 用纯 API 创建 task + 把渲染后的 runner 源码作为 literal script
  注入 script.diff + enqueue 到 default 队列,worker 在 qe-gpu:7.5 容器执行。
"""
from __future__ import annotations

import argparse
import ast
import os
import re
import sys
import json
import shutil
from pathlib import Path

os.environ.setdefault("CLEARML_CONFIG_FILE", os.path.expanduser("~/clearml.conf"))

from clearml import Task  # noqa: E402
from clearml.backend_api.session.client import APIClient  # noqa: E402

HERE = Path(__file__).parent
RUNNER_TEMPLATE = HERE / "runner_template.py"
WORKFLOW_TEMPLATE = HERE / "runner_workflow.py"
DEFAULT_PROJECT = "DFT"
DEFAULT_QUEUE = "default"

# runner_template.py 中的占位符(仅替换这些 token,其余原样保留)
_PLACEHOLDERS = (
    "__QE_INPUT__",
    "__QE_BINARY__",
    "__MPI_NP__",
    "__CALC_TYPE__",
    "__TASK_PROJECT__",
    "__TASK_NAME__",
)


# ===== 提交 =====

def detect_calc_type(input_text: str) -> str:
    """从 .in 的 calculation = 'xxx' 推断计算类型,默认 scf。"""
    m = re.search(r"calculation\s*=\s*['\"](\w+)['\"]", input_text)
    return m.group(1) if m else "scf"


def render_runner(
    *, input_text: str, binary: str, np_count: int, calc_type: str,
    project: str, name: str,
) -> str:
    """把参数填入 runner_template.py,返回可注入的整份源码。"""
    src = RUNNER_TEMPLATE.read_text()
    replacements = {
        "__QE_INPUT__": input_text,
        "__QE_BINARY__": binary,
        "__MPI_NP__": str(np_count),
        "__CALC_TYPE__": calc_type,
        "__TASK_PROJECT__": project,
        "__TASK_NAME__": name,
    }
    for ph, val in replacements.items():
        if ph not in src:
            raise RuntimeError(f"runner 模板缺少占位符 {ph}")
        src = src.replace(ph, val)
    ast.parse(src)  # 渲染后必须是合法 Python
    return src


def _resolve_project(client: APIClient, name: str) -> str:
    """按名称取/建项目,返回 project id。"""
    try:
        proj = client.projects.get_or_create(name=name)
        return proj.id
    except Exception:
        found = client.projects.get_all(name=name)
        if not found:
            raise RuntimeError(f"项目 {name!r} 不存在且无法创建")
        return found[0].id


def submit_qe(
    *,
    input_file: str | Path,
    task_name: str,
    project: str = DEFAULT_PROJECT,
    tags: list[str] | None = None,
    binary: str = "pw.x",
    np_count: int = 1,
    calc_type: str | None = None,
    queue: str = DEFAULT_QUEUE,
    enqueue: bool = True,
) -> str:
    """提交一个 DFT task,返回 task id。enqueue=False 时只创建不入队。"""
    input_text = Path(input_file).read_text()
    if calc_type is None:
        calc_type = detect_calc_type(input_text)
    tags = tags or ["qe-7.5", "gpu", calc_type]

    rendered = render_runner(
        input_text=input_text, binary=binary, np_count=np_count,
        calc_type=calc_type, project=project, name=task_name,
    )

    client = APIClient()
    proj_id = _resolve_project(client, project)
    task = client.tasks.create(
        name=task_name,
        type="training",
        project=proj_id,
        tags=tags,
        script=dict(
            repository="", branch="", version_num="",
            entry_point="qe_runner.py", working_dir=".",
            diff=rendered, binary="python3",
            requirements=dict(pip=["clearml"]),
        ),
    )
    tid = task.id
    print(f"✅ Task {tid} 已创建,脚本已注入(calculation={calc_type}, {binary} -np {np_count})")
    if enqueue:
        client.tasks.enqueue(task=tid, queue_name=queue)
        print(f"   已排入 {queue} 队列")
        print(f"   Web UI: {_get_web_ui_url()}  项目: {project}")
    else:
        print(f"   (enqueue=False,未入队)")
    return tid
def submit_workflow(
    *,
    workflow_dir: str | Path,
    task_name: str,
    project: str = DEFAULT_PROJECT,
    tags: list[str] | None = None,
    queue: str = DEFAULT_QUEUE,
    enqueue: bool = True,
) -> str:
    """提交一个多步 QE workflow(能带/DOS/电荷密度)为 ClearML task,返回 task id。"""
    workflow_dir = Path(workflow_dir)
    steps_file = workflow_dir / "steps.json"
    if not steps_file.is_file():
        raise RuntimeError(f"算例目录缺少 steps.json: {workflow_dir}")
    cfg = json.loads(steps_file.read_text())
    calc_type = cfg["type"]

    # 读取每个 .in 文件内容,构建 WORKFLOW_STEPS
    workflow_steps = []
    for sd in cfg["steps"]:
        inp = workflow_dir / sd["input"]
        if not inp.is_file():
            raise RuntimeError(f"步骤输入文件不存在: {inp}")
        workflow_steps.append({
            "input": inp.read_text(),
            "binary": sd.get("binary", "pw.x"),
            "np": sd.get("np", 1),
        })

    # 渲染 runner_workflow.py
    src = WORKFLOW_TEMPLATE.read_text()
    wf_json = json.dumps(workflow_steps, ensure_ascii=False)
    for ph, val in {
        "__WORKFLOW_STEPS__": wf_json,
        "__CALC_TYPE__": calc_type,
        "__TASK_PROJECT__": project,
        "__TASK_NAME__": task_name,
    }.items():
        if ph not in src:
            raise RuntimeError(f"workflow 模板缺少占位符 {ph}")
        src = src.replace(ph, val)
    ast.parse(src)

    tags = tags or ["qe-7.5", "gpu", calc_type]
    client = APIClient()
    proj_id = _resolve_project(client, project)
    task = client.tasks.create(
        name=task_name, type="training", project=proj_id, tags=tags,
        script=dict(
            repository="", branch="", version_num="",
            entry_point="qe_workflow.py", working_dir=".",
            diff=src, binary="python3",
            requirements=dict(pip=["clearml"]),
        ),
    )
    tid = task.id
    steps_desc = " → ".join(s["binary"] for s in workflow_steps)
    print(f"✅ Task {tid} 已创建(workflow: {calc_type}, {len(workflow_steps)} 步: {steps_desc})")
    if enqueue:
        client.tasks.enqueue(task=tid, queue_name=queue)
        print(f"   已排入 {queue} 队列")
        print(f"   Web UI: {_get_web_ui_url()}  项目: {project}")
    else:
        print(f"   (enqueue=False,未入队)")
    return tid
CONV_TEMPLATE = HERE / "runner_conv.py"
DEFAULT_ECUT_LIST = [20, 25, 30, 35, 40]


def submit_conv_test(
    *,
    input_file: str | Path,
    task_name: str,
    project: str = DEFAULT_PROJECT,
    tags: list[str] | None = None,
    ecut_list: list[float] | None = None,
    queue: str = DEFAULT_QUEUE,
    enqueue: bool = True,
) -> str:
    """提交 ecutwfc 收敛测试 task,返回 task id。"""
    input_text = Path(input_file).read_text()
    ecut_list = ecut_list or DEFAULT_ECUT_LIST

    src = CONV_TEMPLATE.read_text()
    for ph, val in {
        "__BASE_INPUT__": input_text,
        "__ECUT_LIST__": json.dumps(ecut_list),
        "__TASK_PROJECT__": project,
        "__TASK_NAME__": task_name,
    }.items():
        if ph not in src:
            raise RuntimeError(f"conv 模板缺少占位符 {ph}")
        src = src.replace(ph, val)
    ast.parse(src)

    tags = tags or ["qe-7.5", "gpu", "conv-test"]
    client = APIClient()
    proj_id = _resolve_project(client, project)
    task = client.tasks.create(
        name=task_name, type="training", project=proj_id, tags=tags,
        script=dict(
            repository="", branch="", version_num="",
            entry_point="qe_conv.py", working_dir=".",
            diff=src, binary="python3",
            requirements=dict(pip=["clearml"]),
        ),
    )
    tid = task.id
    print(f"✅ Task {tid} 已创建(ecutwfc 收敛测试: {ecut_list} Ry,共 {len(ecut_list)} 个点)")
    if enqueue:
        client.tasks.enqueue(task=tid, queue_name=queue)
        print(f"   已排入 {queue} 队列")
        print(f"   Web UI: {_get_web_ui_url()}  项目: {project}")
    else:
        print(f"   (enqueue=False,未入队)")
    return tid


# ===== 查询 =====

def status_task(task_id: str) -> dict:
    """查任务状态 + 关键指标,返回结构化信息。"""
    t = Task.get_task(task_id)
    t.reload()
    scalars = t.get_last_scalar_metrics()
    flat = {}
    for series, metrics in scalars.items():
        for name, vals in metrics.items():
            flat[f"{series}/{name}"] = vals.get("last")
    return {
        "id": task_id,
        "name": t.name,
        "status": t.status,
        "created": str(t.data.created),
        "completed": str(t.data.completed) if t.data.completed else None,
        "scalars": flat,
        "artifacts": list((t.artifacts or {}).keys()),
    }


def fetch_artifact(
    task_id: str, artifact_name: str = "qe_output", out_path: str | None = None,
) -> str:
    """下载任务产物到本地,返回本地路径。out_path 省略则用缓存路径。"""
    t = Task.get_task(task_id)
    arts = t.artifacts or {}
    if artifact_name not in arts:
        avail = ", ".join(arts.keys()) or "(无)"
        raise RuntimeError(f"task {task_id} 没有产物 {artifact_name},可用:{avail}")
    local = arts[artifact_name].get_local_copy()
    if out_path:
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(local, out)
        return str(out)
    return local

def _get_web_ui_url() -> str:
    """从 ~/clearml.conf 读 web_server 地址(用于打印 Web UI 链接);读不到返回占位。"""
    cfg_path = os.environ.get("CLEARML_CONFIG_FILE", os.path.expanduser("~/clearml.conf"))
    try:
        text = Path(cfg_path).read_text()
        m = re.search(r"web_server\s*:\s*(\S+)", text)
        return m.group(1) if m else "<在 ~/clearml.conf 配置>"
    except OSError:
        return "<在 ~/clearml.conf 配置>"
def check_task(task_id: str, results_dir: str | Path = "results") -> dict:
    """查任务状态;若已完成则自动下载全部产物到 results/<task_id>/。

    异步流程:不阻塞等待。完成→下载产物;未完成→只返回当前状态。
    """
    info = status_task(task_id)
    if info["status"] == "completed" and info["artifacts"]:
        out_root = Path(results_dir) / task_id
        out_root.mkdir(parents=True, exist_ok=True)
        downloaded = {}
        for art in info["artifacts"]:
            try:
                p = fetch_artifact(task_id, art, out_root / art)
                downloaded[art] = p
            except Exception as e:
                downloaded[art] = f"(下载失败: {e})"
        info["results_dir"] = str(out_root)
        info["downloaded"] = downloaded
    return info


def recent_tasks(project: str = DEFAULT_PROJECT, limit: int = 10) -> list[dict]:
    """列最近 N 个任务。"""
    tasks = Task.get_tasks(
        project_name=project, task_filter=dict(order_by=["-created"]),
    )
    return [
        {"id": t.id, "name": t.name, "status": t.status, "created": str(t.data.created)}
        for t in tasks[:limit]
    ]


# ===== CLI =====

def _cmd_submit(args) -> int:
    # workflow 模式:提交多步计算(能带/DOS/电荷密度)
    if getattr(args, "workflow", None):
        wf_path = Path(args.workflow)
        if not wf_path.is_dir():
            print(f"❌ 算例目录不存在:{wf_path}", file=sys.stderr)
            return 2
        tags = [t for t in args.tags.split(",") if t] if args.tags else None
        tid = submit_workflow(
            workflow_dir=wf_path, task_name=args.name, project=args.project,
            tags=tags, queue=args.queue, enqueue=not args.no_enqueue,
        )
        return 0

    # 单文件模式
    if not args.input:
        print("❌ 需要 --input <文件> 或 --workflow <目录>", file=sys.stderr)
        return 2
    input_path = Path(args.input)
    if not input_path.is_file():
        print(f"❌ 输入文件不存在:{input_path}", file=sys.stderr)
        return 2
    input_text = input_path.read_text()
    calc_type = args.calc_type or detect_calc_type(input_text)

    if args.dry_run:
        rendered = render_runner(
            input_text=input_text, binary=args.binary, np_count=args.np,
            calc_type=calc_type, project=args.project, name=args.name,
        )
        out = Path("/tmp") / f"qe_runner_rendered_{os.getpid()}.py"
        out.write_text(rendered)
        print(f"✅ dry-run:渲染后的 runner 已写到 {out}(calculation={calc_type})")
        return 0

    tags = [t for t in args.tags.split(",") if t] if args.tags else None
    tid = submit_qe(
        input_file=input_path, task_name=args.name, project=args.project,
        tags=tags, binary=args.binary, np_count=args.np, calc_type=calc_type,
        queue=args.queue, enqueue=not args.no_enqueue,
    )
    return 0


def _cmd_status(args) -> int:
    info = status_task(args.task_id)
    print(f"任务: {info['name']}  ({info['id']})")
    print(f"状态: {info['status']}")
    print(f"创建: {info['created']}")
    if info["completed"]:
        print(f"完成: {info['completed']}")
    if info["scalars"]:
        print("结果:")
        for k, v in info["scalars"].items():
            print(f"  {k} = {v}")
    if info["artifacts"]:
        print(f"产物: {', '.join(info['artifacts'])}")
    return 0


def _cmd_fetch(args) -> int:
    path = fetch_artifact(args.task_id, args.artifact, args.out)
    print(f"✅ 已下载 {args.artifact}: {path}")
    return 0


def _cmd_recent(args) -> int:
    rows = recent_tasks(args.project, args.limit)
    if not rows:
        print(f"(项目 {args.project} 无任务)")
        return 0
    print(f"{'状态':10} {'任务名':28} {'id':34} 创建时间")
    print("-" * 95)
    for r in rows:
        print(f"{r['status']:10} {r['name'][:28]:28} {r['id']:34} {r['created'][:19]}")
    return 0


def _cmd_check(args) -> int:
    info = check_task(args.task_id, args.results_dir)
    print(f"任务: {info['name']}  ({info['id']})")
    print(f"状态: {info['status']}")
    if info["status"] == "completed":
        if info.get("scalars"):
            print("结果:")
            for k, v in info["scalars"].items():
                print(f"  {k} = {v}")
        if info.get("results_dir"):
            print(f"📦 产物已下载到 {info['results_dir']}")
        else:
            print("(无产物可下载)")
    else:
        print("⏳ 还在计算中,稍后再运行 check 查看进度")
    return 0


def _cmd_conv_test(args) -> int:
    input_path = Path(args.input)
    if not input_path.is_file():
        print(f"❌ 输入文件不存在:{input_path}", file=sys.stderr)
        return 2
    ecut_list = None
    if args.ecut:
        ecut_list = [float(x) for x in args.ecut.split(",")]
    tags = [t for t in args.tags.split(",") if t] if args.tags else None
    tid = submit_conv_test(
        input_file=input_path, task_name=args.name, project=args.project,
        tags=tags, ecut_list=ecut_list, queue=args.queue,
        enqueue=not args.no_enqueue,
    )
    return 0



def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="clearml-qe", description="ClearML QE DFT 任务工具(提交/查状态/取结果/列任务)",
    )
    sub = p.add_subparsers(dest="command", required=True)

    ps = sub.add_parser("submit", help="提交 QE 计算到 ClearML")
    ps.add_argument("--input", "-i", default=None, help="QE 输入文件 .in 路径(单步计算)")
    ps.add_argument("--workflow", "-w", default=None, help="多步算例目录(含 steps.json,用于能带/DOS/电荷密度)")
    ps.add_argument("--name", "-n", required=True, help="task 名称")
    ps.add_argument("--project", default=DEFAULT_PROJECT)
    ps.add_argument("--tags", default="", help="逗号分隔的标签")
    ps.add_argument("--binary", default="pw.x", help="QE 程序(pw.x/ph.x/...)")
    ps.add_argument("--np", type=int, default=1, help="MPI 进程数")
    ps.add_argument("--calc-type", default=None, help="计算类型;省略则从 .in 自动推断")
    ps.add_argument("--queue", default=DEFAULT_QUEUE)
    ps.add_argument("--no-enqueue", action="store_true", help="只创建不入队(验证用)")
    ps.add_argument("--dry-run", action="store_true", help="只渲染模板,不调用 API")

    pst = sub.add_parser("status", help="查任务状态和结果")
    pst.add_argument("task_id", help="task id")

    pf = sub.add_parser("fetch", help="下载任务产物到本地")
    pf.add_argument("task_id", help="task id")
    pf.add_argument("--artifact", default="qe_output", help="产物名(默认 qe_output)")
    pf.add_argument("--out", default=None, help="本地保存路径(省略则用缓存路径)")

    pr = sub.add_parser("recent", help="列最近任务")
    pr.add_argument("--project", default=DEFAULT_PROJECT)
    pr.add_argument("--limit", type=int, default=10)
    pc = sub.add_parser("conv-test", help="ecutwfc 截断能收敛测试")
    pc.add_argument("--input", "-i", required=True, help="基础 QE .in 文件")
    pc.add_argument("--name", "-n", required=True, help="task 名称")
    pc.add_argument("--ecut", default=None, help="截断能列表,逗号分隔(默认 20,25,30,35,40)")
    pc.add_argument("--project", default=DEFAULT_PROJECT)
    pc.add_argument("--tags", default="", help="逗号分隔的标签")
    pc.add_argument("--queue", default=DEFAULT_QUEUE)
    pc.add_argument("--no-enqueue", action="store_true", help="只创建不入队(验证用)")

    pck = sub.add_parser("check", help="查任务状态;若完成自动下载全部产物")
    pck.add_argument("task_id", help="task id")
    pck.add_argument("--results-dir", default="results", help="产物下载目录(默认 results/)")

    args = p.parse_args(argv)
    if args.command == "submit":
        return _cmd_submit(args)
    if args.command == "status":
        return _cmd_status(args)
    if args.command == "fetch":
        return _cmd_fetch(args)
    if args.command == "recent":
        return _cmd_recent(args)
    if args.command == "conv-test":
        return _cmd_conv_test(args)
    if args.command == "check":
        return _cmd_check(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
