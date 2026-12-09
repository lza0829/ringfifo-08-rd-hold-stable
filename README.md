# 环队 · 夹心读值保持

同步环形 FIFO 观测台。本题核心契约：**读数据只在成功出队沿更新为当时队头；
两次成功出队之间保持稳定，写活动（含满态被抑制的写）不得改写保持值。**

## 目录

- `rtl/ring_fifo.v` — 环队底座（同步读写、满空/水位、读数据保持）
- `rtl/ring_fifo_top.v` — 8/16/32 三档封装
- `tb/tb_ring_fifo.v` — 夹具：原演阵 + 夹心保持逐拍核对（参考模型由写入数据独立推导）
- `mutants/` — 两个红态负例：`ring_fifo_pollute.v`（后写污染）、`ring_fifo_zero.v`（恒零伪装）
- `synth/check_latches.ys` — 锁存哨（`select -assert-none t:$_DLATCH_*`，与后端同口径）
- `backend/` — FastAPI 观测服务（仿真/综合/演阵/对拍/导出/轮次/验收）
- `frontend/` — React 观测台（队册廊·水位牌·入队席·出队席·波迹屏·综合哨·演阵表·机况条）

## 夹具要点（不看末态，逐拍核）

测试台每拍打印：

- `ROW` 全字段（含 `win` 保持窗标志、`exp` 期望读值、`rst` 复位）
- `HOLD` 保持窗逐拍（含中间写拍的 `wr/wd`）
- `DEQ` 成功出队沿（读值须等于当时队头）
- `CHK` 逐项汇总（`hold_window` / `hold_mid_write` / `iso_neighbor` / `rdv_model` / `empty_read` …）

激励覆盖：多写入队 → 单次出队 → **穿插中环五写与切档抽测** → 切回继续写不出队 → **再次出队**；
另起空读段验证被抑制读不更新读数据。参考模型按写入数据推导期望值，恒零伪装必被 `rdv_model` 判红。

## 红/绿两态导出

```
GET /api/export/summary?起手=export   # 绿态：整包通过、判定「绿态·保持稳定」
GET /api/export/red?key=red_pollute   # 红态：整包未过、判定「红态·夹心污染」
```

导出文件落在 `data/exports/`，文件名含微秒级时间戳，红绿可分。

## 两条验收（结论同轮可核）

```
POST /api/accept/run {"路径":"sim"}     # 从仿真起手：仿真→导出→综合→同拍→红态
POST /api/accept/run {"路径":"export"}  # 从导出起手：导出→仿真→综合→同拍→红态
```

两路径都返回 `逐项`（仿真/综合/锁存/红态变体/同拍/进程异常），断言两者一致。

## 轮次

```
POST /api/round/run   # 仿真+综合+红态+同拍，穿插再跑一次综合
```

每轮结束 `仿真次数` 与 `综合次数` 必须上升，穿插综合锁存须灭（`锁存全灭`）。

## 门闩（`/api/limits`）

进程异常 / 仿真对拍 / **读值保持** / **红态判出** / **三处同拍** / **轮次递增** /
锁存告警 / 仿真耗时 / 综合耗时。任一门红整次未完成。

## 本地运行

后端容器已装 `iverilog`+`yosys`：

```
docker compose up --build
# 后端 :13020   前端 :8020
```

测试（容器或本地装好工具链后）：

```
cd backend && python -m pytest tests -q
```
