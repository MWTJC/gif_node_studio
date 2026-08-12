"""QtAsyncio 迁移原型验证：真实 3→1 合并计划端到端 + 取消 + 超时 + 入口冒烟。

- 端到端：GifInput → Format → {Brightness/Saturation/Hue 三分支} → RGBA通道合并 → GIF合成，
  7 步全部提交、拓扑顺序正确、GIF 产物存在（纯 asyncio.run，无 Qt）。
- 协作取消：慢步骤进行中 set cancel_event → 下一个进度检查点抛 PlanCancelled。
- 单步超时：假卡死步骤（忽略取消、2s 才返回）被 wait_for 超时放弃 → StepTimedOut，
  专属线程池留备用槽位，弃置后 runner 仍可继续运行。
- QtAsyncio 入口冒烟：offscreen QApplication + QtAsyncio.run(keep_running=False)
  跑通真实计划（GUI 线程编排 + 线程池重活），并自动恢复默认事件循环策略。
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import threading
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from anime_gif_node_studio.async_runner import (
    AsyncPlanRunner,
    PlanCancelled,
    PlanStep,
    StepTimedOut,
)
from anime_gif_node_studio.backend import MediaBackend
from anime_gif_node_studio.nodes import (
    BrightnessNode,
    ChannelMergeNode,
    FormatNode,
    GifExportNode,
    GifInputNode,
    HueNode,
    SaturationNode,
)

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "gif_sample" / "transparent.gif"


def build_merge_plan(sample: str) -> list[PlanStep]:
    """3 条平行分支（亮度/饱和度/色相）→ RGBA 通道合并 → GIF 合成。"""

    def step(node_id, node_class, params, upstream):
        return PlanStep(node_id, node_class, params, tuple(upstream))

    none = ("none", None, "")
    return [
        step("src", GifInputNode, {"path": sample}, [none]),
        step("fmt", FormatNode, {"scale_percent": 100}, [("planned", "src", "")]),
        step("r", BrightnessNode, {"amount": 15.0}, [("planned", "fmt", "")]),
        step("g", SaturationNode, {"amount": 10.0}, [("planned", "fmt", "")]),
        step("b", HueNode, {"amount": 5.0}, [("planned", "fmt", "")]),
        step("merge", ChannelMergeNode, {}, [
            ("planned", "r", "红通道"),
            ("planned", "g", "绿通道"),
            ("planned", "b", "蓝通道"),
            none,
        ]),
        step("out", GifExportNode, {
            "fps": 12.0,
            "size_percent": 100,
            "optimize_layers": False,
            "optimize_transparency": False,
            "transparent_preview": False,
        }, [("planned", "merge", "")]),
    ]


class _OkStub:
    NODE_NAME = "ok-stub"

    @classmethod
    def execute(cls, inputs, params, backend):
        return "ok"


class _HangStub:
    """假卡死步骤：忽略取消，2s 后才返回（等价原生调用死锁/慢执行）。"""

    NODE_NAME = "hang-stub"

    @classmethod
    def execute(cls, inputs, params, backend):
        release: threading.Event = params["release"]
        release.wait(2.0)
        return "hung-done"


def test_async_merge_plan_end_to_end(tmp_path):
    """真实 3→1 合并计划：7 步全提交、拓扑顺序正确、GIF 产物存在。"""
    events = []

    async def scenario():
        plan = build_merge_plan(str(SAMPLE))
        runner = AsyncPlanRunner(
            MediaBackend(str(tmp_path / "ws")),
            step_timeout=120,
            on_step=lambda ev: events.append(ev),
        )
        try:
            return await runner.run(plan)
        finally:
            runner.close()

    produced = asyncio.run(scenario())
    assert set(produced) == {"src", "fmt", "r", "g", "b", "merge", "out"}
    order = [ev.node_id for ev in events if ev.kind == "committed"]
    assert order.index("src") < order.index("fmt") < order.index("merge") < order.index("out")
    for branch in ("r", "g", "b"):
        assert order.index(branch) < order.index("merge"), f"{branch} 必须先于 merge 提交"
    out = produced["out"]
    assert Path(out).exists(), f"GIF 产物应存在：{out}"


def test_async_cancel_at_next_checkpoint():
    """运行中取消：慢步骤不受影响地跑完，下一个进度检查点抛 PlanCancelled。"""
    cancel = threading.Event()

    async def scenario():
        runner = AsyncPlanRunner(
            MediaBackend(tempfile.mkdtemp(prefix="async_cancel_")),
            step_timeout=30,
            cancel_event=cancel,
        )
        plan = [PlanStep("hang", _HangStub, {"release": threading.Event()}, ())]
        plan += build_merge_plan(str(SAMPLE))

        async def do_cancel():
            await asyncio.sleep(0.1)
            cancel.set()

        canceller = asyncio.create_task(do_cancel())
        try:
            with pytest.raises(PlanCancelled):
                await runner.run(plan)
        finally:
            await canceller
            runner.close()
            await asyncio.sleep(1.9)  # 让 2s 慢步骤跑完，避免进程退出挂起

    asyncio.run(scenario())


def test_async_step_timeout_abandons_and_continues(tmp_path):
    """超时放弃卡死步骤后，runner 仍可用（专属线程池留备用槽位）。"""
    async def scenario():
        runner = AsyncPlanRunner(
            MediaBackend(str(tmp_path / "ws2")), step_timeout=0.3
        )
        try:
            with pytest.raises(StepTimedOut):
                await runner.run([PlanStep("hang", _HangStub, {"release": threading.Event()}, ())])
            # 弃置后仍可运行正常计划
            produced = await runner.run([PlanStep("ok", _OkStub, {}, ())])
            assert produced["ok"] == "ok"
        finally:
            runner.close()
            await asyncio.sleep(1.8)  # 让被弃置的 2s 假卡死线程跑完

    asyncio.run(scenario())


def test_production_entry_smoke():
    """生产入口冒烟（子进程）：QtAsyncio 运行中循环 + MainWindow 全链路。

    覆盖 app.py 同款 ``QtAsyncio.run`` 入口、运行中循环的 get_running_loop
    路径、run_to → AsyncExecutionWorker → 节点执行 → 提交 → 退出。
    """
    import subprocess
    import sys

    project = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["PYTHONPATH"] = str(project / "src")
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, str(project / "prototypes" / "async_app_smoke.py")],
        capture_output=True, text=True, timeout=120, env=env,
        cwd=str(project),
    )
    assert proc.returncode == 0, (
        f"生产入口冒烟失败：\nstdout={proc.stdout}\nstderr={proc.stderr}"
    )
    assert "SMOKE_OK:" in proc.stdout, f"缺少 SMOKE_OK 标记：{proc.stdout!r}"


def test_qtasyncio_entry_smoke():
    """QtAsyncio 入口冒烟（子进程隔离，避免污染共享 qapp 与事件循环策略）。

    子进程跑真实 3→1 合并计划：GUI 线程编排 + 线程池重活 + app.quit 结束
    嵌套 exec。成功时打印 ``SMOKE_OK:<输出gif路径>``。
    """
    import subprocess
    import sys

    project = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["PYTHONPATH"] = str(project / "src")
    env["QT_QPA_PLATFORM"] = "offscreen"
    proc = subprocess.run(
        [sys.executable, str(project / "prototypes" / "async_smoke.py"), str(SAMPLE)],
        capture_output=True, text=True, timeout=120, env=env,
        cwd=str(project),
    )
    assert proc.returncode == 0, f"smoke 失败：\nstdout={proc.stdout}\nstderr={proc.stderr}"
    marker = next(
        (line for line in proc.stdout.splitlines() if line.startswith("SMOKE_OK:")),
        None,
    )
    assert marker, f"缺少 SMOKE_OK 标记：{proc.stdout!r}"
    out = marker.split(":", 1)[1]
    assert Path(out).exists(), f"冒烟输出 GIF 应存在：{out}"
