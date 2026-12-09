# -*- coding: utf-8 -*-
"""跑 iverilog 仿真与 yosys 综合；解析节拍表与锁存告警。"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .catalog import DRILLS, INSTANCES


@dataclass
class RunStats:
    sim_count: int = 0
    synth_count: int = 0
    drill_count: int = 0
    mutant_count: int = 0
    round_count: int = 0
    accept_count: int = 0
    process_faults: int = 0
    last_sim_ms: float = 0.0
    last_synth_ms: float = 0.0
    history: list[dict[str, Any]] = field(default_factory=list)


# 红态变体：故意在两次出队之间改写读数据，用于证明夹具按中间拍判红
#   pollute = 读数据每拍跟随当前队头（中间写拍被后写污染）
#   zero    = 读数据恒零（假装稳定，负例）
MUTANTS: dict[str, dict[str, str]] = {
    "red_pollute": {
        "文件": "mutants/ring_fifo_pollute.v",
        "标题": "夹心污染",
        "说明": "读数据随当前队头漂移，两次出队之间被后写改写。",
    },
    "red_zero": {
        "文件": "mutants/ring_fifo_zero.v",
        "标题": "恒零伪装",
        "说明": "读数据恒为零，假装两次出队之间稳定。",
    },
}


class RingWorkspace:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.rtl = self.root / "rtl"
        self.tb = self.root / "tb"
        self.synth_dir = self.root / "synth"
        self.exports_dir = self.root / "data" / "exports"
        self.stats = RunStats()
        self._last_sim: dict[str, Any] | None = None
        self._last_synth: dict[str, Any] | None = None
        self._mutant_runs: dict[str, dict[str, Any]] = {}
        self._last_round: dict[str, Any] | None = None
        self._iverilog = shutil.which("iverilog")
        self._vvp = shutil.which("vvp")
        self._yosys = shutil.which("yosys")

    def catalog_view(self) -> dict[str, Any]:
        return {"实例": INSTANCES, "说明": "三套环深可供切换演阵与仿真。"}

    def tool_status(self) -> dict[str, Any]:
        return {
            "仿真器": bool(self._iverilog and self._vvp),
            "综合器": bool(self._yosys),
            "说明": "缺工具时门闩记为未过，须在容器内安装工具链。",
        }

    def _parse_rows(self, log: str) -> list[dict[str, Any]]:
        rows = []
        pat = re.compile(
            r"ROW\s+(\d+)\s+rst=(\d+)\s+sel=(\d+)\s+wr=(\d+)\s+wd=([0-9a-fA-F]+)\s+rd=(\d+)\s+rdv=([0-9a-fA-F]+)\s+"
            r"full=(\d+)\s+empty=(\d+)\s+af=(\d+)\s+ae=(\d+)\s+lvl=(\d+)\s+win=(\d+)\s+exp=([0-9a-fA-F]+)"
        )
        for m in pat.finditer(log):
            rows.append(
                {
                    "节拍": int(m.group(1)),
                    "复位": "是" if m.group(2) == "1" else "否",
                    "深度档": int(m.group(3)),
                    "写使能": "是" if m.group(4) == "1" else "否",
                    "写数据": m.group(5).upper(),
                    "读使能": "是" if m.group(6) == "1" else "否",
                    "读数据": m.group(7).upper(),
                    "满": "是" if m.group(8) == "1" else "否",
                    "空": "是" if m.group(9) == "1" else "否",
                    "几乎满": "是" if m.group(10) == "1" else "否",
                    "几乎空": "是" if m.group(11) == "1" else "否",
                    "水位": int(m.group(12)),
                    "保持窗": "是" if m.group(13) == "1" else "否",
                    "期望读值": m.group(14).upper(),
                }
            )
        return rows

    def _parse_deq(self, log: str) -> list[dict[str, Any]]:
        """成功出队沿：读数据须为当时队头。"""
        out = []
        pat = re.compile(r"DEQ\s+row=(\d+)\s+sel=(\d+)\s+val=([0-9a-fA-F]+)\s+exp=([0-9a-fA-F]+)")
        for m in pat.finditer(log):
            val, exp = m.group(3).upper(), m.group(4).upper()
            out.append(
                {
                    "节拍": int(m.group(1)),
                    "深度档": int(m.group(2)),
                    "读数据": val,
                    "期望": exp,
                    "一致": val == exp,
                }
            )
        return out

    def _parse_chk(self, log: str) -> list[dict[str, Any]]:
        """测试台逐项核对行（CHK）——后端据此判定红/绿，不看末态。"""
        out = []
        pat = re.compile(r"CHK\s+(\w+)\s+ok=(\d+)\s+beats=(\d+)\s+bad=(\d+)")
        for m in pat.finditer(log):
            out.append(
                {
                    "项": m.group(1),
                    "通过": m.group(2) == "1",
                    "核拍数": int(m.group(3)),
                    "坏拍数": int(m.group(4)),
                }
            )
        return out

    def _parse_hold(self, log: str) -> list[dict[str, Any]]:
        """保持窗逐拍行；中间写拍同样列出，供席/波迹/导出同拍对拍。"""
        out = []
        pat = re.compile(
            r"HOLD\s+row=(\d+)\s+sel=(\d+)\s+wr=(\d+)\s+wd=([0-9a-fA-F]+)\s+exp=([0-9a-fA-F]+)\s+act=([0-9a-fA-F]+)\s+ok=(\d+)"
        )
        for m in pat.finditer(log):
            out.append(
                {
                    "节拍": int(m.group(1)),
                    "深度档": int(m.group(2)),
                    "写": "是" if m.group(3) == "1" else "否",
                    "写数据": m.group(4).upper(),
                    "期望": m.group(5).upper(),
                    "读数据": m.group(6).upper(),
                    "一致": m.group(7) == "1",
                }
            )
        return out

    def run_sim(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not (self._iverilog and self._vvp):
            self.stats.process_faults += 1
            self.stats.sim_count += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.last_sim_ms = ms
            out = {
                "通过": False,
                "失败条数": 1,
                "耗时毫秒": round(ms, 2),
                "节拍": [],
                "日志摘要": "未找到仿真器，无法跑波形对拍",
                "末态水位": None,
                "末态满": None,
                "末态空": None,
            }
            self._last_sim = out
            self.stats.history.append({"时间": time.strftime("%Y-%m-%d %H:%M:%S"), "动作": "仿真", "结果": "未过"})
            return out

        with tempfile.TemporaryDirectory(prefix="ringfifo-sim-") as td:
            out_vvp = Path(td) / "tb.vvp"
            cmd_c = [
                self._iverilog,
                "-g2012",
                "-o",
                str(out_vvp),
                str(self.rtl / "ring_fifo.v"),
                str(self.rtl / "ring_fifo_top.v"),
                str(self.tb / "tb_ring_fifo.v"),
            ]
            try:
                c = subprocess.run(cmd_c, capture_output=True, text=True, timeout=120)
                if c.returncode != 0:
                    raise RuntimeError((c.stdout or "") + (c.stderr or ""))
                r = subprocess.run([self._vvp, str(out_vvp)], capture_output=True, text=True, timeout=120)
                log = (r.stdout or "") + (r.stderr or "")
            except Exception as ex:  # noqa: BLE001
                self.stats.process_faults += 1
                ms = (time.perf_counter() - t0) * 1000
                self.stats.last_sim_ms = ms
                self.stats.sim_count += 1
                out = {
                    "通过": False,
                    "失败条数": 1,
                    "耗时毫秒": round(ms, 2),
                    "节拍": [],
                    "日志摘要": f"仿真异常: {ex}",
                    "末态水位": None,
                    "末态满": None,
                    "末态空": None,
                }
                self._last_sim = out
                return out

        rows = self._parse_rows(log)
        chk = self._parse_chk(log)
        deq = self._parse_deq(log)
        hold = self._parse_hold(log)
        fail_n = 0
        if re.search(r"FAIL\s+count=(\d+)", log):
            fail_n = int(re.search(r"FAIL\s+count=(\d+)", log).group(1))
        elif "PASS all" not in log:
            fail_n = max(1, len(re.findall(r"^FAIL", log, re.M)))
        # 逐拍核对：必须看到 CHK 各项且全部 ok，且逐拍行非空；缺项视为未过
        chk_bad = [c for c in chk if not c["通过"]]
        hold_bad = [h for h in hold if not h["一致"]]
        deq_bad = [d for d in deq if not d["一致"]]
        verify_ok = (
            bool(rows)
            and bool(chk)
            and not chk_bad
            and not hold_bad
            and not deq_bad
            and all(c["核拍数"] > 0 for c in chk if c["项"] != "beat_map")
        )
        last = rows[-1] if rows else None
        ms = (time.perf_counter() - t0) * 1000
        self.stats.last_sim_ms = ms
        self.stats.sim_count += 1
        out = {
            "通过": fail_n == 0 and verify_ok,
            "失败条数": fail_n + len(chk_bad) + len(hold_bad) + len(deq_bad),
            "耗时毫秒": round(ms, 2),
            "节拍": rows,
            "保持窗": hold,
            "出队沿": deq,
            "逐项核对": chk,
            "日志摘要": "仿真通过" if (fail_n == 0 and verify_ok) else f"仿真未过，失败 {fail_n} 条",
            "末态水位": last["水位"] if last else None,
            "末态满": last["满"] if last else None,
            "末态空": last["空"] if last else None,
        }
        self._last_sim = out
        self.stats.history.append(
            {
                "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
                "动作": "仿真",
                "耗时毫秒": round(ms, 2),
                "结果": "通过" if out["通过"] else "未过",
            }
        )
        return out

    def run_synth(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        if not self._yosys:
            self.stats.process_faults += 1
            self.stats.synth_count += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.last_synth_ms = ms
            out = {
                "通过": False,
                "锁存告警": 1,
                "耗时毫秒": round(ms, 2),
                "说明": "未找到综合器，无法检查锁存",
            }
            self._last_synth = out
            return out

        script = f"""
read_verilog {self.rtl / 'ring_fifo.v'} {self.rtl / 'ring_fifo_top.v'}
hierarchy -check -top ring_fifo_top
proc; opt
# 故意用 always 里的组合倾向检查：统计 dlatch 类单元
synth -top ring_fifo_top
stat
"""
        try:
            r = subprocess.run(
                [self._yosys, "-Q", "-p", script],
                capture_output=True,
                text=True,
                timeout=180,
                cwd=str(self.root),
            )
            log = (r.stdout or "") + (r.stderr or "")
        except Exception as ex:  # noqa: BLE001
            self.stats.process_faults += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.last_synth_ms = ms
            self.stats.synth_count += 1
            out = {"通过": False, "锁存告警": 1, "耗时毫秒": round(ms, 2), "说明": f"综合异常: {ex}"}
            self._last_synth = out
            return out

        # 只认推断锁存与 $_DLATCH 单元；避免把日志里普通英文误计
        latch_hits = len(re.findall(r"inferred latch", log, re.I))
        latch_hits += len(re.findall(r"\$_DLATCH", log))
        ms = (time.perf_counter() - t0) * 1000
        self.stats.last_synth_ms = ms
        self.stats.synth_count += 1
        ok = r.returncode == 0 and latch_hits == 0
        out = {
            "通过": ok,
            "锁存告警": latch_hits,
            "耗时毫秒": round(ms, 2),
            "说明": "综合无锁存告警" if ok else f"综合未过或出现锁存告警 {latch_hits}",
            # 综合哨输出端：读数据保持寄存器
            "读数据保持": {
                "读数据寄存器数": len(re.findall(r"\\rd_data", log)),
                "锁存哨": "灭" if latch_hits == 0 else "亮",
                "说明": "读数据走时序寄存器，综合不得推断锁存。",
            },
        }
        self._last_synth = out
        self.stats.history.append(
            {
                "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
                "动作": "综合",
                "耗时毫秒": round(ms, 2),
                "结果": "通过" if ok else "未过",
            }
        )
        return out

    def _sim_cmd(self, rtl_file: Path) -> list[str]:
        return [
            self._iverilog,
            "-g2012",
            "-o",
            "",
            str(rtl_file),
            str(self.rtl / "ring_fifo_top.v"),
            str(self.tb / "tb_ring_fifo.v"),
        ]

    def run_mutant(self, key: str) -> dict[str, Any]:
        """跑红态变体：同一夹具，须按中间拍判红（失败且保持窗/出队沿有坏拍）。"""
        meta = MUTANTS.get(key)
        if not meta:
            raise ValueError(f"未知变体 {key}")
        t0 = time.perf_counter()
        if not (self._iverilog and self._vvp):
            self.stats.process_faults += 1
            self.stats.mutant_count += 1
            out = {"编号": key, "标题": meta["标题"], "通过": False, "判红": False,
                   "说明": "未找到仿真器", "耗时毫秒": 0.0, "保持窗坏拍": 0, "出队沿坏拍": 0,
                   "仿真通过": False, "失败条数": 0, "日志摘要": "未找到仿真器"}
            self._mutant_runs[key] = out
            return out

        src = self.root / meta["文件"]
        if not src.exists():
            self.stats.process_faults += 1
            self.stats.mutant_count += 1
            out = {"编号": key, "标题": meta["标题"], "通过": False, "判红": False,
                   "说明": f"缺少变体文件 {meta['文件']}", "耗时毫秒": 0.0,
                   "保持窗坏拍": 0, "出队沿坏拍": 0, "仿真通过": False, "失败条数": 0,
                   "日志摘要": "缺少变体文件"}
            self._mutant_runs[key] = out
            return out

        with tempfile.TemporaryDirectory(prefix=f"ringfifo-{key}-") as td:
            vvp = Path(td) / "tb.vvp"
            try:
                c = subprocess.run(
                    [self._iverilog, "-g2012", "-o", str(vvp), str(src),
                     str(self.rtl / "ring_fifo_top.v"), str(self.tb / "tb_ring_fifo.v")],
                    capture_output=True, text=True, timeout=120,
                )
                if c.returncode != 0:
                    raise RuntimeError((c.stdout or "") + (c.stderr or ""))
                r = subprocess.run([self._vvp, str(vvp)], capture_output=True, text=True, timeout=120)
                log = (r.stdout or "") + (r.stderr or "")
            except Exception as ex:  # noqa: BLE001
                self.stats.process_faults += 1
                ms = (time.perf_counter() - t0) * 1000
                self.stats.mutant_count += 1
                out = {"编号": key, "标题": meta["标题"], "通过": False, "判红": False,
                       "说明": f"变体仿真异常: {ex}", "耗时毫秒": round(ms, 2),
                       "保持窗坏拍": 0, "出队沿坏拍": 0, "仿真通过": False, "失败条数": 0,
                       "日志摘要": "变体仿真异常"}
                self._mutant_runs[key] = out
                return out

        fail_n = 0
        m = re.search(r"FAIL\s+count=(\d+)", log)
        if m:
            fail_n = int(m.group(1))
        rows = self._parse_rows(log)
        chk = self._parse_chk(log)
        hold = self._parse_hold(log)
        deq = self._parse_deq(log)
        hold_bad = sum(1 for h in hold if not h["一致"])
        deq_bad = sum(1 for d in deq if not d["一致"])
        ms = (time.perf_counter() - t0) * 1000
        self.stats.mutant_count += 1
        judged_red = fail_n > 0 and (hold_bad > 0 or deq_bad > 0)
        last = rows[-1] if rows else None
        sim_data = {
            "通过": False,
            "失败条数": fail_n,
            "耗时毫秒": round(ms, 2),
            "节拍": rows,
            "保持窗": hold,
            "出队沿": deq,
            "逐项核对": chk,
            "日志摘要": f"红态 · 失败 {fail_n}",
            "末态水位": last["水位"] if last else None,
            "末态满": last["满"] if last else None,
            "末态空": last["空"] if last else None,
        }
        out = {
            "编号": key,
            "标题": meta["标题"],
            "说明": meta["说明"],
            "通过": judged_red,          # 夹具应判红
            "判红": judged_red,          # 语义别名
            "仿真通过": fail_n == 0 and "PASS all" in log,
            "失败条数": fail_n,
            "保持窗坏拍": hold_bad,
            "出队沿坏拍": deq_bad,
            "耗时毫秒": round(ms, 2),
            "日志摘要": f"红态已判出 · 失败 {fail_n} · 保持窗坏拍 {hold_bad}",
            "仿真": sim_data,            # 供红态导出复用逐拍真值
        }
        self._mutant_runs[key] = out
        return out

    def run_all_mutants(self) -> dict[str, Any]:
        rows = [self.run_mutant(k) for k in MUTANTS]
        fails = sum(1 for r in rows if not r["通过"])
        return {
            "变体": rows,
            "未判红条数": fails,
            "整批通过": fails == 0,
            "说明": "红态变体须被中间拍判红；绿态为主仿真。",
        }

    def summarize_mutants(self, force: bool = False) -> dict[str, Any]:
        """优先复用已有变体结果；force 时才重跑（避免状态端点开销）。"""
        if force or not self._mutant_runs:
            return self.run_all_mutants()
        rows = list(self._mutant_runs.values())
        fails = sum(1 for r in rows if not r["判红"])
        return {
            "变体": rows,
            "未判红条数": fails,
            "整批通过": fails == 0,
            "说明": "复用最近一轮红态结果。",
        }


    def level_view(self) -> dict[str, Any]:
        sim = self._last_sim or self.run_sim()
        return {
            "水位": sim.get("末态水位"),
            "满": sim.get("末态满"),
            "空": sim.get("末态空"),
            "说明": "取最近一次仿真末态；未跑过则先自动仿真。",
            "仿真通过": sim.get("通过"),
        }

    def wave_view(self) -> dict[str, Any]:
        sim = self._last_sim or self.run_sim()
        return {
            "节拍": sim.get("节拍") or [],
            "保持窗": sim.get("保持窗") or [],
            "出队沿": sim.get("出队沿") or [],
            "逐项核对": sim.get("逐项核对") or [],
            "摘要": sim.get("日志摘要"),
            "通过": sim.get("通过"),
            "仿真次数": self.stats.sim_count,
        }

    def deck_view(self) -> dict[str, Any]:
        """出队席：只呈现「成功出队沿」与「保持窗」的读值，供与波迹同拍对拍。"""
        sim = self._last_sim or self.run_sim()
        return {
            "出队沿": sim.get("出队沿") or [],
            "保持窗": sim.get("保持窗") or [],
            "仿真通过": sim.get("通过"),
            "仿真次数": self.stats.sim_count,
            "说明": "读数据只在成功出队沿更新为当时队头；两次出队之间保持不变。",
        }

    def consistency_view(self) -> dict[str, Any]:
        """出队席 / 波迹屏读列 / 导出摘要 三处同拍同值。"""
        sim = self._last_sim or self.run_sim()
        rows = sim.get("节拍") or []
        deq = sim.get("出队沿") or []
        hold = sim.get("保持窗") or []
        row_by_beat = {r["节拍"]: r for r in rows}

        checks: list[dict[str, Any]] = []
        # 1) 出队沿：席值 == 波迹读列 == 期望队头
        ok_deq = True
        for d in deq:
            r = row_by_beat.get(d["节拍"])
            wave_val = r["读数据"] if r else None
            same = wave_val == d["读数据"] == d["期望"]
            ok_deq = ok_deq and same
            checks.append({
                "部位": "出队沿", "节拍": d["节拍"],
                "出队席": d["读数据"], "波迹读列": wave_val, "期望队头": d["期望"],
                "一致": same,
            })
        # 2) 保持窗：席保持值 == 波迹读列（含中间写拍）
        ok_hold = True
        for h in hold:
            r = row_by_beat.get(h["节拍"])
            wave_val = r["读数据"] if r else None
            same = wave_val == h["期望"] == h["读数据"]
            ok_hold = ok_hold and same
            checks.append({
                "部位": "保持窗", "节拍": h["节拍"],
                "出队席": h["读数据"], "波迹读列": wave_val, "期望队头": h["期望"],
                "写": h["写"], "写数据": h["写数据"], "一致": same,
            })
        return {
            "通过": ok_deq and ok_hold and bool(deq) and bool(hold),
            "仿真次数": self.stats.sim_count,
            "出队沿一致": ok_deq,
            "保持窗一致": ok_hold,
            "明细": checks,
            "说明": "出队席、波迹屏读列、导出摘要三处同拍同值。",
        }

    def run_drill(self, code: str) -> dict[str, Any]:
        meta = next((d for d in DRILLS if d["编号"] == code), None)
        if not meta:
            raise ValueError(f"未知演阵 {code}")
        sim = self.run_sim()
        self.stats.drill_count += 1
        ok = False
        detail = ""
        last_rows = sim.get("节拍") or []
        hold = sim.get("保持窗") or []
        deq = sim.get("出队沿") or []
        chk = sim.get("逐项核对") or []
        chk_by = {c["项"]: c for c in chk}
        last = last_rows[-1] if last_rows else None
        if code == "A08":
            ok = bool(sim.get("通过"))
            detail = sim.get("日志摘要") or ""
        elif code == "A13":
            c = chk_by.get("hold_window")
            c2 = chk_by.get("hold_mid_write")
            ok = (c is not None and c["通过"] and c["核拍数"] > 0
                  and c2 is not None and c2["通过"] and c2["核拍数"] > 0
                  and any(h["写"] == "是" for h in hold))
            detail = f"保持窗 {c['核拍数'] if c else 0} 拍 · 中间写拍 {c2['核拍数'] if c2 else 0}"
        elif code == "A14":
            good = sum(1 for d in deq if d["一致"])
            ok = bool(deq) and good == len(deq) and sim.get("失败条数", 1) == 0
            detail = f"出队沿 {len(deq)} 拍均命中队头" if ok else f"出队沿仅 {good}/{len(deq)} 一致"
        elif code == "A15":
            c = chk_by.get("iso_neighbor")
            ok = c is not None and c["通过"] and c["核拍数"] > 0
            detail = f"邻档抽测 {c['核拍数'] if c else 0} 拍，切回保持窗未串"
        elif code == "A16":
            mut = self.run_all_mutants()
            ok = mut["整批通过"]
            detail = "；".join(f"{r['编号']}判红={r['判红']}" for r in mut["变体"])
        elif code == "A01":
            ok = any(r["空"] == "是" and r["水位"] == 0 and r["深度档"] == 0 for r in last_rows)
            detail = "空读段可见" if ok else "未见空水位零"
        elif code == "A05":
            ok = any(r["满"] == "是" and r["水位"] == 8 and r["深度档"] == 0 for r in last_rows)
            detail = "浅环满态可见" if ok else "未见满态"
        elif code == "A06":
            # 浅环段内出现复位清零（满态之后再空）
            saw_full = False
            ok = False
            for r in last_rows:
                if r["深度档"] == 0 and r["满"] == "是":
                    saw_full = True
                if saw_full and r["深度档"] == 0 and r["水位"] == 0 and r["空"] == "是":
                    ok = True
                    break
            detail = "复位清零可见" if ok else "复位后未清零"
        elif code == "A07":
            ok = any(r["深度档"] == 1 and r["水位"] == 10 for r in last_rows)
            detail = "中环十写入队可见" if ok else "未见中环水位十"
        elif code == "A03":
            ok = any(r["深度档"] == 0 and r["水位"] == 5 for r in last_rows)
            detail = "五写入队可见" if ok else "未见水位五"
        elif code == "A04":
            ok = any(r["深度档"] == 0 and r["水位"] == 3 for r in last_rows)
            detail = "半出队回落可见" if ok else "未见水位三"
        elif code == "A02":
            # 满后继续写水位不变：找满态后续同水位
            ok = False
            for i, r in enumerate(last_rows):
                if r["满"] == "是" and r["深度档"] == 0:
                    for r2 in last_rows[i + 1 : i + 4]:
                        if r2["水位"] == r["水位"]:
                            ok = True
                            break
                if ok:
                    break
            detail = "满写抑制可见" if ok else "未见满写抑制"
        elif code == "A09":
            ok = any(r["深度档"] == 2 and r["水位"] == 20 for r in last_rows)
            detail = "深环二十写入队可见" if ok else "未见深环水位二十"
        elif code == "A10":
            ok = any(r["深度档"] == 2 and r["水位"] == 12 for r in last_rows)
            detail = "深环半出回落可见" if ok else "未见深环水位十二"
        elif code == "A11":
            ok = any(r["满"] == "是" and r["几乎满"] == "是" and r["深度档"] == 0 for r in last_rows)
            detail = "几乎满线可见" if ok else "未见几乎满"
        elif code == "A12":
            ok = any(r["满"] == "是" and r["水位"] == 8 and r["深度档"] == 0 for r in last_rows)
            detail = "同拍读写后满态仍可见" if ok else "未见满态守恒"
        else:
            ok = bool(sim.get("通过"))
            detail = "整包仿真口径"
        return {
            "编号": code,
            "标题": meta["标题"],
            "核对通过": ok and sim.get("失败条数", 1) == 0 if code != "A08" else ok,
            "说明": detail,
            "耗时毫秒": sim.get("耗时毫秒"),
            "进程异常": 0,
        }

    def run_all_drills(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        rows = [self.run_drill(d["编号"]) for d in DRILLS]
        ms = (time.perf_counter() - t0) * 1000
        fails = sum(1 for r in rows if not r["核对通过"])
        return {
            "明细": rows,
            "未过条数": fails,
            "耗时毫秒": round(ms, 2),
            "进程异常合计": self.stats.process_faults,
            "整批通过": fails == 0,
        }

    # ------------------------------------------------------------------
    # 轮次与验收：两条起手路径，每次轮次后仿真/综合计数须递增
    # ------------------------------------------------------------------
    def _summary_text(self, sim: dict[str, Any], synth: dict[str, Any],
                      mutants: dict[str, Any], cons: dict[str, Any],
                      stamp: str) -> tuple[str, list[dict[str, Any]]]:
        sim_ok = bool(sim.get("通过")) and int(sim.get("失败条数") or 0) == 0
        synth_ok = bool(synth.get("通过")) and int(synth.get("锁存告警") or 0) == 0
        red_ok = bool(mutants.get("整批通过"))
        cons_ok = bool(cons.get("通过"))
        hold_bad = sum(1 for h in (sim.get("保持窗") or []) if not h["一致"])
        deq_bad = sum(1 for d in (sim.get("出队沿") or []) if not d["一致"])
        chk_bad = sum(1 for c in (sim.get("逐项核对") or []) if not c["通过"])
        # 中间写拍里读值被改的拍数（导出摘要反相的直接证据）
        mid_write_rows = [h for h in (sim.get("保持窗") or []) if h["写"] == "是"]
        lines = [
            "环队 · 夹心保持摘要",
            f"时间戳：{stamp}",
            f"判定：{'绿态·保持稳定' if (sim_ok and synth_ok and red_ok and cons_ok and hold_bad == 0) else '红态·夹心污染'}",
            f"仿真：{'通过' if sim_ok else '未过'} · 失败 {sim.get('失败条数')} · 核拍 {len(sim.get('节拍') or [])}",
            f"保持窗：核 {len(sim.get('保持窗') or [])} 拍 · 坏 {hold_bad} · 中间写拍 {len(mid_write_rows)}",
            f"出队沿：核 {len(sim.get('出队沿') or [])} 拍 · 坏 {deq_bad} · 逐项坏 {chk_bad}",
            f"末态水位：{sim.get('末态水位')} · 满：{sim.get('末态满')} · 空：{sim.get('末态空')}",
            f"综合：{'通过' if synth_ok else '未过'} · 锁存告警 {synth.get('锁存告警')}",
            f"红态变体：{'全部判红' if red_ok else '有未判红'} · 未判红 {mutants.get('未判红条数')}",
            f"三处同拍：{'一致' if cons_ok else '不一致'} · 出队沿 {cons.get('出队沿一致')} · 保持窗 {cons.get('保持窗一致')}",
            f"仿真次数：{self.stats.sim_count} · 综合次数：{self.stats.synth_count}",
        ]
        # 保持窗逐拍表：席读列与波迹读列并列，导出后可与另两处对拍
        lines.append("保持窗读值（节拍 · 写 · 写数据 · 读数据）：")
        for h in (sim.get("保持窗") or [])[:40]:
            lines.append(
                f"- 拍{h['节拍']} · 写{h['写']} · wd={h['写数据']} · rdv={h['读数据']} · 期望={h['期望']}"
            )
        lines.append("出队沿（节拍 · 队头 · 单/跨档）：")
        for d in (sim.get("出队沿") or [])[:40]:
            lines.append(f"- 拍{d['节拍']} · sel{d['深度档']} · rdv={d['读数据']}")
        lines.append(f"轮次：{self._last_round.get('轮次') if self._last_round else '-'}")
        return "\n".join(lines), [{"内容": ln} for ln in lines]

    def export_red(self, key: str = "red_pollute") -> dict[str, Any]:
        """留取夹心污染红态导出：用变体真实逐拍值，时间戳与绿态可分。"""
        mut = self.run_mutant(key)
        sim = mut.get("仿真") or {}
        cons_bad = {"通过": False, "出队沿一致": False, "保持窗一致": False,
                    "明细": [], "说明": "红态读值漂移，三处不同拍。"}
        mutants = {"整批通过": False, "未判红条数": 1, "变体": [mut]}
        synth = self._last_synth or {}
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        text, lines = self._summary_text(sim, synth, mutants, cons_bad, stamp)
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        stem = time.strftime("%Y%m%d-%H%M%S")
        fname = f"{stem}-{int(time.time()*1e6)%1000000:06d}-red-{key}.txt"
        (self.exports_dir / fname).write_text(text, encoding="utf-8")
        return {
            "标题": "夹心保持摘要",
            "时间戳": stamp,
            "文件": fname,
            "正文": text,
            "行": lines,
            "整包通过": False,
            "变体": mut,
            "仿真": sim,
        }

    def export_package(self, from_sim: bool = False) -> dict[str, Any]:
        """导出摘要。
        from_sim=False（从导出起手）：若未跑则先仿真再综合；
        from_sim=True（从仿真起手）：复用已有仿真结论，缺则补跑，再补综合。
        """
        if from_sim and self._last_sim is not None:
            pass
        else:
            self.run_sim()
        if self._last_synth is None:
            self.run_synth()
        sim = self._last_sim or {}
        synth = self._last_synth or {}
        mutants = self.run_all_mutants()
        cons = self.consistency_view()
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        text, lines = self._summary_text(sim, synth, mutants, cons, stamp)
        sim_ok = bool(sim.get("通过")) and int(sim.get("失败条数") or 0) == 0 \
            and bool(synth.get("通过")) and int(synth.get("锁存告警") or 0) == 0
        red_ok = bool(mutants.get("整批通过"))
        cons_ok = bool(cons.get("通过"))
        package_ok = sim_ok and red_ok and cons_ok
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        stem = time.strftime("%Y%m%d-%H%M%S")
        green = f"{stem}-{int(time.time()*1e6)%1000000:06d}-summary.txt"
        (self.exports_dir / green).write_text(text, encoding="utf-8")
        return {
            "标题": "夹心保持摘要",
            "时间戳": stamp,
            "正文": text,
            "行": lines,
            "文件": green,
            "整包通过": package_ok,
            "仿真": sim,
            "综合": synth,
            "红态变体": mutants,
            "同拍一致": cons,
        }

    def run_round(self) -> dict[str, Any]:
        """一轮：仿真 + 综合 + 红态变体 + 三处同拍，后再跑一次综合。"""
        self.stats.round_count = getattr(self.stats, "round_count", 0) + 1
        rnd = self.stats.round_count
        before_sim = self.stats.sim_count
        before_synth = self.stats.synth_count
        sim = self.run_sim()
        synth = self.run_synth()
        mutants = self.run_all_mutants()
        cons = self.consistency_view()
        # 穿插综合：保持窗结论后补跑一次综合，锁存须灭
        synth2 = self.run_synth()
        after_sim = self.stats.sim_count
        after_synth = self.stats.synth_count
        sim_up = (after_sim - before_sim) > 0
        synth_up = (after_synth - before_synth) > 0
        locks_zero = synth.get("锁存告警") == 0 and synth2.get("锁存告警") == 0
        round_ok = (
            bool(sim.get("通过")) and bool(synth.get("通过")) and bool(synth2.get("通过"))
            and bool(mutants.get("整批通过")) and bool(cons.get("通过"))
            and sim_up and synth_up and locks_zero
        )
        self._last_round = {
            "轮次": rnd,
            "仿真次数": after_sim,
            "综合次数": after_synth,
            "仿真递增": sim_up,
            "综合递增": synth_up,
            "锁存全灭": locks_zero,
            "通过": round_ok,
        }
        return {
            "轮次": rnd,
            "通过": round_ok,
            "仿真": sim,
            "综合": synth,
            "穿插综合": synth2,
            "红态变体": mutants,
            "同拍一致": cons,
            "仿真递增": sim_up,
            "综合递增": synth_up,
            "锁存全灭": locks_zero,
            "说明": "每轮须仿真与综合次数均递增，穿插综合锁存须灭。",
        }

    def run_acceptance(self, path: str) -> dict[str, Any]:
        """两条验收：path=sim 从仿真起手；path=export 从导出起手。结论同轮可核。"""
        self.stats.accept_count = getattr(self.stats, "accept_count", 0) + 1

        if path == "sim":
            sim = self.run_sim()
            package = self.export_package()      # 导出（内部会确保综合）
            synth = package.get("综合") or {}
        elif path == "export":
            package = self.export_package()      # 导出起手，内部仿真+综合
            sim = package.get("仿真") or {}
            synth = package.get("综合") or {}
        else:
            raise ValueError(f"未知验收路径 {path}")

        mutants = package.get("红态变体") or self.run_all_mutants()
        cons = package.get("同拍一致") or self.consistency_view()
        # 起手后补跑综合，穿插综合锁存须灭
        synth2 = self.run_synth()

        verdicts = {
            "仿真": bool(sim.get("通过")),
            "综合": bool(synth.get("通过")) and bool(synth2.get("通过")),
            "锁存": synth.get("锁存告警") == 0 and synth2.get("锁存告警") == 0,
            "红态变体": bool(mutants.get("整批通过")),
            "同拍": bool(cons.get("通过")),
            "进程异常": self.stats.process_faults == 0,
        }
        ok = all(verdicts.values())
        return {
            "路径": path,
            "验收轮次": self.stats.accept_count,
            "通过": ok,
            "逐项": verdicts,
            "仿真次数": self.stats.sim_count,
            "综合次数": self.stats.synth_count,
            "仿真": sim,
            "综合": synth,
            "穿插综合": synth2,
            "红态变体": mutants,
            "同拍一致": cons,
            "摘要正文": package.get("正文"),
        }
