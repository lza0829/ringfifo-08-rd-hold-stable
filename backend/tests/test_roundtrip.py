# -*- coding: utf-8 -*-
"""环队观测后端端到端测试：夹具/红绿/同拍/轮次/双验收路径。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

os.environ.setdefault("环队目录", str(Path(__file__).resolve().parents[2]))

from app.main import app  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


def test_status_tools_ready(client):
    st = client.get("/api/status").json()
    assert st["仿真器就绪"] is True
    assert st["综合器就绪"] is True


def test_sim_hold_window_per_beat(client):
    sim = client.post("/api/sim/run").json()["仿真"]
    assert sim["通过"] is True
    assert sim["失败条数"] == 0
    # 逐拍核对项齐全且全部 ok
    chk = {c["项"]: c for c in sim["逐项核对"]}
    for key in ("hold_window", "hold_mid_write", "iso_neighbor", "rdv_model", "empty_read"):
        assert key in chk and chk[key]["通过"] and chk[key]["核拍数"] > 0
    # 中间写拍确实存在，且保持窗内读值稳定
    holds = sim["保持窗"]
    assert any(h["写"] == "是" for h in holds)
    assert all(h["一致"] for h in holds)
    # 出队沿读值均命中当时队头
    assert sim["出队沿"] and all(d["一致"] for d in sim["出队沿"])


def test_sim_slow_budget(client):
    sim = client.post("/api/sim/run").json()["仿真"]
    assert sim["耗时毫秒"] <= 15000


def test_synth_no_latch(client):
    synth = client.post("/api/synth/run").json()["综合"]
    assert synth["通过"] is True
    assert synth["锁存告警"] == 0
    assert synth["读数据保持"]["锁存哨"] == "灭"


def test_red_variants_judged(client):
    m = client.post("/api/mutants/run").json()
    assert m["整批通过"] is True
    for row in m["变体"]:
        assert row["判红"] is True
        assert row["失败条数"] > 0
        assert row["保持窗坏拍"] > 0  # 中间拍被改，非末态蒙混


def test_consistency_three_places(client):
    client.post("/api/sim/run")
    c = client.get("/api/consistency").json()
    assert c["通过"] is True
    assert c["出队沿一致"] and c["保持窗一致"]
    assert len(c["明细"]) > 0
    # 每一明细三处同拍同值
    for item in c["明细"]:
        assert item["出队席"] == item["波迹读列"]


def test_export_green_and_red_separated(client):
    client.post("/api/synth/run")
    g = client.get("/api/export/summary?起手=export").json()
    r = client.get("/api/export/red?key=red_pollute").json()
    assert g["整包通过"] is True
    assert "绿态·保持稳定" in g["正文"]
    assert r["整包通过"] is False
    assert "红态·夹心污染" in r["正文"]
    assert g["文件"] != r["文件"]  # 时间戳可分


def test_round_counters_increase(client):
    before = client.get("/api/status").json()
    rnd = client.post("/api/round/run").json()
    after = client.get("/api/status").json()
    assert rnd["通过"] is True
    assert rnd["仿真递增"] and rnd["综合递增"]
    assert rnd["锁存全灭"] is True
    assert after["仿真次数"] > before["仿真次数"]
    assert after["综合次数"] > before["综合次数"]


def test_acceptance_two_paths_same_conclusion(client):
    a = client.post("/api/accept/run", json={"路径": "sim"}).json()
    b = client.post("/api/accept/run", json={"路径": "export"}).json()
    assert a["通过"] is True and b["通过"] is True
    assert a["逐项"] == b["逐项"]
    assert a["逐项"]["红态变体"] and a["逐项"]["同拍"] and a["逐项"]["锁存"]


def test_no_process_faults(client):
    st = client.get("/api/status").json()
    assert st["进程异常"] == 0
