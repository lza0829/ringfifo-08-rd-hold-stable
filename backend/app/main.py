# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .catalog import DRILLS, INSTANCES
from .workspace import RingWorkspace

ROOT = Path(
    os.environ.get("环队目录")
    or os.environ.get("RINGFIFO_ROOT")
    or str(Path(__file__).resolve().parents[2])
)
SIM_MS_LIMIT = float(os.environ.get("仿真耗时上限毫秒") or 15000)
SYNTH_MS_LIMIT = float(os.environ.get("综合耗时上限毫秒") or 20000)

app = FastAPI(title="环队")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

ws = RingWorkspace(ROOT)


class DrillBody(BaseModel):
    编号: str = Field(min_length=1)


def _gates(extra: dict[str, Any] | None = None) -> dict[str, Any]:
    sim = (extra or {}).get("仿真") or ws._last_sim
    synth = (extra or {}).get("综合") or ws._last_synth
    if sim is None:
        sim = {"通过": False, "失败条数": 1, "耗时毫秒": ws.stats.last_sim_ms}
    if synth is None:
        synth = {"通过": False, "锁存告警": 1, "耗时毫秒": ws.stats.last_synth_ms}
    fail_n = int((extra or {}).get("未过条数", sim.get("失败条数") or 0))
    faults = int((extra or {}).get("进程异常合计", ws.stats.process_faults))
    sim_ms = float(sim.get("耗时毫秒") or 0)
    synth_ms = float(synth.get("耗时毫秒") or 0)
    latch = int(synth.get("锁存告警") or 0)

    # 读值保持：保持窗逐拍 + 中间写拍 + 出队沿，须全部一致
    hold = sim.get("保持窗") or []
    deq = sim.get("出队沿") or []
    hold_bad = sum(1 for h in hold if not h["一致"])
    deq_bad = sum(1 for d in deq if not d["一致"])
    hold_ok = bool(hold) and bool(deq) and hold_bad == 0 and deq_bad == 0 and fail_n == 0

    # 红态变体：全部被中间拍判红（负例不能漏网）
    mut = extra.get("红态变体") if extra else None
    if mut is None:
        mut = ws.summarize_mutants(force=not ws._mutant_runs)
    red_ok = bool(mut.get("整批通过"))

    # 三处同拍：出队席 / 波迹读列 / 导出摘要 同拍同值
    cons = extra.get("同拍一致") if extra else None
    if cons is None:
        cons = ws.consistency_view()
    cons_ok = bool(cons.get("通过"))

    # 轮次递增：每轮仿真、综合次数须上升，穿插综合锁存须灭
    rnd = extra.get("轮次") if extra else ws._last_round
    round_ok = True if rnd is None else bool(rnd.get("通过"))

    return {
        "进程异常": {"通过": faults == 0, "实际": faults, "上限": 0, "说明": "仿真/综合不得异常退出"},
        "仿真对拍": {
            "通过": bool(sim.get("通过")) and fail_n == 0,
            "实际": fail_n,
            "上限": 0,
            "说明": "波形节拍与期望水位须一致",
        },
        "读值保持": {
            "通过": hold_ok,
            "实际": hold_bad + deq_bad,
            "上限": 0,
            "说明": f"保持窗{len(hold)}拍/出队沿{len(deq)}拍，中间写拍须不改读值",
        },
        "红态判出": {
            "通过": red_ok,
            "实际": int(mut.get("未判红条数") or 0),
            "上限": 0,
            "说明": "夹心污染与恒零伪装须被中间拍判红",
        },
        "三处同拍": {
            "通过": cons_ok,
            "实际": len(cons.get("明细") or []),
            "上限": 0,
            "说明": "出队席/波迹读列/导出摘要同拍同值",
        },
        "轮次递增": {
            "通过": round_ok,
            "实际": (rnd or {}).get("轮次"),
            "上限": None,
            "说明": "每轮仿真、综合次数须上升；穿插综合锁存须灭",
        },
        "锁存告警": {
            "通过": latch == 0 and bool(synth.get("通过")),
            "实际": latch,
            "上限": 0,
            "说明": "综合不得推断锁存",
        },
        "仿真耗时": {
            "通过": sim_ms <= SIM_MS_LIMIT,
            "实际毫秒": round(sim_ms, 2),
            "上限毫秒": SIM_MS_LIMIT,
            "说明": "单次仿真耗时",
        },
        "综合耗时": {
            "通过": synth_ms <= SYNTH_MS_LIMIT,
            "实际毫秒": round(synth_ms, 2),
            "上限毫秒": SYNTH_MS_LIMIT,
            "说明": "单次综合耗时",
        },
    }


@app.get("/api/health")
def health():
    return {"状态": "正常", "服务": "环队"}


@app.get("/api/status")
def status():
    tools = ws.tool_status()
    return {
        "仿真次数": ws.stats.sim_count,
        "综合次数": ws.stats.synth_count,
        "演阵次数": ws.stats.drill_count,
        "变体次数": ws.stats.mutant_count,
        "轮次": ws.stats.round_count,
        "验收轮次": ws.stats.accept_count,
        "进程异常": ws.stats.process_faults,
        "实例数": len(INSTANCES),
        "仿真器就绪": tools["仿真器"],
        "综合器就绪": tools["综合器"],
        "说明": "环队观测台运行中。队册、水位、波迹与综合哨均可查看。",
    }


@app.get("/api/catalog")
def catalog():
    return ws.catalog_view()


@app.get("/api/level")
def level():
    return ws.level_view()


@app.get("/api/wave")
def wave():
    return ws.wave_view()


@app.get("/api/deck")
def deck():
    """出队席：成功出队沿与保持窗的读值。"""
    return ws.deck_view()


@app.get("/api/consistency")
def consistency():
    """三处同拍：出队席 / 波迹读列 / 导出摘要。"""
    return ws.consistency_view()


@app.post("/api/sim/run")
def sim_run():
    sim = ws.run_sim()
    gates = _gates({"仿真": sim})
    return {"仿真": sim, "门槛": gates}


@app.post("/api/synth/run")
def synth_run():
    synth = ws.run_synth()
    gates = _gates({"综合": synth})
    return {"综合": synth, "门槛": gates}


@app.get("/api/mutants")
def mutants_list():
    return {"变体": ws.summarize_mutants(force=False)["变体"]}


@app.post("/api/mutants/run")
def mutants_run():
    batch = ws.run_all_mutants()
    gates = _gates({"红态变体": batch})
    batch["门槛"] = gates
    return batch


@app.get("/api/export/red")
def export_red(key: str = "red_pollute"):
    """留取红态导出，时间戳与绿态可分。"""
    try:
        pkg = ws.export_red(key)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return pkg


@app.post("/api/round/run")
def round_run():
    rnd = ws.run_round()
    gates = _gates(
        {
            "仿真": rnd["仿真"],
            "综合": rnd["穿插综合"],
            "红态变体": rnd["红态变体"],
            "同拍一致": rnd["同拍一致"],
            "轮次": {
                "轮次": rnd["轮次"],
                "通过": rnd["通过"],
            },
        }
    )
    rnd["门槛"] = gates
    return rnd


class AcceptanceBody(BaseModel):
    路径: str = Field(default="sim")


@app.post("/api/accept/run")
def accept_run(body: AcceptanceBody):
    try:
        res = ws.run_acceptance(body.路径)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    gates = _gates(
        {
            "仿真": res["仿真"],
            "综合": res["穿插综合"],
            "红态变体": res["红态变体"],
            "同拍一致": res["同拍一致"],
        }
    )
    res["门槛"] = gates
    return res


@app.get("/api/limits")
def limits():
    return {"门槛": _gates({}), "工具": ws.tool_status()}


@app.get("/api/drills")
def drills():
    return {"演阵": DRILLS}


@app.post("/api/drill/run")
def drill_run(body: DrillBody):
    try:
        row = ws.run_drill(body.编号)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    gates = _gates({"未过条数": 0 if row["核对通过"] else 1})
    return {"结果": row, "门槛": gates}


@app.post("/api/drill/run-all")
def drill_all():
    batch = ws.run_all_drills()
    # 整批前确保综合也跑过，五门可同轮看
    if ws._last_synth is None:
        ws.run_synth()
    gates = _gates(
        {
            "未过条数": batch["未过条数"],
            "进程异常合计": batch["进程异常合计"],
            "仿真": ws._last_sim,
            "综合": ws._last_synth,
        }
    )
    batch["门槛"] = gates
    batch["整批通过"] = all(g["通过"] for g in gates.values())
    return batch


@app.get("/api/export/summary")
def export_summary(起手: str = "export"):
    """导出摘要。起手=export 时由导出触发仿真+综合；起手=sim 时复用仿真结论再补综合。"""
    if 起手 == "sim":
        pkg = ws.export_package(from_sim=True)
    elif 起手 == "export":
        pkg = ws.export_package(from_sim=False)
    else:
        raise HTTPException(400, f"未知起手 {起手}")
    gates = _gates(
        {
            "仿真": pkg.get("仿真"),
            "综合": pkg.get("综合"),
            "红态变体": pkg.get("红态变体"),
            "同拍一致": pkg.get("同拍一致"),
        }
    )
    return {
        "标题": pkg["标题"],
        "时间戳": pkg["时间戳"],
        "文件": pkg.get("文件"),
        "正文": pkg["正文"],
        "行": pkg["行"],
        "整包通过": all(g["通过"] for g in gates.values()),
        "仿真": pkg["仿真"],
        "综合": pkg["综合"],
        "红态变体": pkg["红态变体"],
        "同拍一致": pkg["同拍一致"],
        "门槛": gates,
    }
