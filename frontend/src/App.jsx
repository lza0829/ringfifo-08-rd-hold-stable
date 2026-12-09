import { useCallback, useEffect, useMemo, useState } from 'react'

const tabs = ['队册廊', '水位牌', '入队席', '出队席', '波迹屏', '综合哨', '演阵表', '机况条']

async function api(path, opts) {
  const res = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const t = await res.text()
    throw new Error(t || res.statusText)
  }
  return res.json()
}

function Badge({ ok, text }) {
  return <span className={`badge ${ok ? 'ok' : 'bad'}`}>{text}</span>
}

function LevelGauge({ level, depth = 32 }) {
  const pct = Math.max(0, Math.min(100, ((Number(level) || 0) / depth) * 100))
  return (
    <div className="gauge-wrap">
      <div className="label">水位柱</div>
      <div className="gauge" aria-hidden="true">
        <div className="gauge-fill" style={{ height: `${pct}%` }} />
      </div>
      <div className="gauge-meta">{level ?? '-'} / {depth}</div>
    </div>
  )
}

export default function App() {
  const [tab, setTab] = useState('队册廊')
  const [busy, setBusy] = useState(false)
  const [flash, setFlash] = useState('')
  const [status, setStatus] = useState(null)
  const [catalog, setCatalog] = useState(null)
  const [level, setLevel] = useState(null)
  const [wave, setWave] = useState(null)
  const [limits, setLimits] = useState(null)
  const [synth, setSynth] = useState(null)
  const [drills, setDrills] = useState([])
  const [drillRows, setDrillRows] = useState([])
  const [exportText, setExportText] = useState('')
  const [deck, setDeck] = useState(null)
  const [cons, setCons] = useState(null)
  const [mutants, setMutants] = useState(null)
  const [round, setRound] = useState(null)
  const [accept, setAccept] = useState(null)

  const depthHint = useMemo(() => {
    const last = (wave?.节拍 || []).slice(-1)[0]
    if (!last) return 32
    if (last.深度档 === 0) return 8
    if (last.深度档 === 1) return 16
    return 32
  }, [wave])

  const refreshStatus = useCallback(async () => {
    setStatus(await api('/api/status'))
  }, [])

  const loadTab = useCallback(
    async (name) => {
      setBusy(true)
      setFlash('')
      try {
        if (name === '机况条' || name === '队册廊') await refreshStatus()
        if (name === '队册廊') setCatalog(await api('/api/catalog'))
        if (name === '水位牌' || name === '入队席' || name === '出队席') {
          setLevel(await api('/api/level'))
          setWave(await api('/api/wave'))
        }
        if (name === '波迹屏') {
          setWave(await api('/api/wave'))
          setCons(await api('/api/consistency'))
        }
        if (name === '出队席') {
          setDeck(await api('/api/deck'))
          setCons(await api('/api/consistency'))
        }
        if (name === '综合哨') {
          const r = await api('/api/limits')
          setLimits(r.门槛)
          setCons(await api('/api/consistency'))
          setMutants(await api('/api/mutants'))
        }
        if (name === '演阵表') {
          const d = await api('/api/drills')
          setDrills(d.演阵 || [])
        }
      } catch (e) {
        setFlash(String(e.message || e))
      } finally {
        setBusy(false)
      }
    },
    [refreshStatus],
  )

  useEffect(() => {
    loadTab(tab)
  }, [tab, loadTab])

  useEffect(() => {
    refreshStatus().catch(() => {})
  }, [refreshStatus])

  async function runSim() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/sim/run', { method: 'POST' })
      setLevel({
        水位: r.仿真?.末态水位,
        满: r.仿真?.末态满,
        空: r.仿真?.末态空,
        仿真通过: r.仿真?.通过,
        说明: r.仿真?.日志摘要,
      })
      setWave({ 节拍: r.仿真?.节拍 || [], 摘要: r.仿真?.日志摘要, 通过: r.仿真?.通过 })
      setLimits(r.门槛)
      setCons(await api('/api/consistency'))
      setDeck(await api('/api/deck'))
      setFlash(r.仿真?.通过 ? `仿真通过 · ${r.仿真?.耗时毫秒} ms` : `仿真未过 · ${r.仿真?.日志摘要}`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runSynth() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/synth/run', { method: 'POST' })
      setSynth(r.综合)
      setLimits(r.门槛)
      setFlash(r.综合?.通过 ? `综合通过 · 锁存告警 ${r.综合?.锁存告警}` : r.综合?.说明)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runDrill(code) {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/drill/run', {
        method: 'POST',
        body: JSON.stringify({ 编号: code }),
      })
      setDrillRows((prev) => [r.结果, ...prev].slice(0, 20))
      setLimits(r.门槛)
      setFlash(`${r.结果.标题} · ${r.结果.核对通过 ? '核对通过' : '未过'}`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runAllDrills() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/drill/run-all', { method: 'POST' })
      setDrillRows(r.明细 || [])
      setLimits(r.门槛)
      setFlash(`整批演阵 · 未过 ${r.未过条数} · 耗时 ${r.耗时毫秒} ms`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function exportSummary() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/export/summary')
      setExportText(r.正文 || '')
      setFlash(r.整包通过 ? '摘要已导出 · 门闩全过' : '摘要已导出 · 仍有门未过')
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runMutants() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/mutants/run', { method: 'POST' })
      setMutants(r)
      setLimits(r.门槛)
      setFlash(r.整批通过 ? '红态变体全部判红' : `有 ${r.未判红条数} 个变体未判红`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runRound() {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/round/run', { method: 'POST' })
      setRound(r)
      setLimits(r.门槛)
      setCons(r.同拍一致)
      setMutants({ 变体: r.红态变体?.变体, 整批通过: r.红态变体?.整批通过, 未判红条数: r.红态变体?.未判红条数 })
      setFlash(`轮次 ${r.轮次} · ${r.通过 ? '整轮通过' : '有门未过'} · 仿真+${r.仿真递增 ? '是' : '否'} · 综合+${r.综合递增 ? '是' : '否'}`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  async function runAccept(path) {
    setBusy(true)
    setFlash('')
    try {
      const r = await api('/api/accept/run', {
        method: 'POST',
        body: JSON.stringify({ 路径: path }),
      })
      setAccept(r)
      setLimits(r.门槛)
      setCons(r.同拍一致)
      setExportText(r.摘要正文 || '')
      setFlash(`验收[${path === 'sim' ? '从仿真' : '从导出'}] · ${r.通过 ? '通过' : '未过'}`)
      await refreshStatus()
    } catch (e) {
      setFlash(String(e.message || e))
    } finally {
      setBusy(false)
    }
  }

  const headCopy = {
    队册廊: '三套环深入册。点开水位牌看柱位，再到波迹屏对节拍。',
    水位牌: '满、空与当前水位。左侧水位柱按最近仿真末态抬升。',
    入队席: '写口激励看水位是否抬升；满时不得再涨。',
    出队席: '成功出队沿读值=当时队头；两次出队之间读值须稳，中间写拍不得改写。',
    波迹屏: '仿真节拍时间线。深色板只出表格字段，不堆原始数据块。',
    综合哨: '综合锁存、红态判出、三处同拍与轮次递增。任一门红整次未完成。',
    演阵表: '内置满空与水位演阵。跑完再回综合哨核对。',
    机况条: '服务计数与工具链就绪。确认仿真器、综合器都亮。',
  }

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand-mark">
          <h1>环队</h1>
          <span>同步环形队列观测台</span>
        </div>
        <div className="live-chips">
          <span className={`chip ${status?.仿真器就绪 ? 'on' : 'off'}`}>
            仿真器 {status?.仿真器就绪 ? '就绪' : '未就绪'}
          </span>
          <span className={`chip ${status?.综合器就绪 ? 'on' : 'off'}`}>
            综合器 {status?.综合器就绪 ? '就绪' : '未就绪'}
          </span>
          <span className="chip">仿真 {status?.仿真次数 ?? 0}</span>
          <span className="chip">综合 {status?.综合次数 ?? 0}</span>
        </div>
      </header>

      <div className="workspace">
        <nav className="rail" aria-label="观测面">
          {tabs.map((name) => (
            <button
              key={name}
              type="button"
              className={tab === name ? 'on' : ''}
              onClick={() => setTab(name)}
            >
              {name}
            </button>
          ))}
        </nav>

        <main className="stage">
          <div className="stage-head">
            <div>
              <h2>{tab}</h2>
              <p>{headCopy[tab]}</p>
            </div>
            <div className="ops">
              {(tab === '水位牌' || tab === '入队席' || tab === '出队席' || tab === '波迹屏') && (
                <button className="btn" disabled={busy} onClick={runSim}>跑仿真</button>
              )}
              {tab === '综合哨' && (
                <>
                  <button className="btn" disabled={busy} onClick={runSynth}>跑综合</button>
                  <button className="btn ghost" disabled={busy} onClick={runSim}>跑仿真</button>
                  <button className="btn ghost" disabled={busy} onClick={runMutants}>跑红态变体</button>
                  <button className="btn" disabled={busy} onClick={runRound}>跑一轮（仿真+综合+对拍）</button>
                  <button className="btn ghost" disabled={busy} onClick={() => runAccept('sim')}>验收·从仿真</button>
                  <button className="btn ghost" disabled={busy} onClick={() => runAccept('export')}>验收·从导出</button>
                </>
              )}
              {(tab === '波迹屏' || tab === '综合哨') && (
                <button className="btn ghost" disabled={busy} onClick={exportSummary}>导出队况摘要</button>
              )}
              {tab === '演阵表' && (
                <button className="btn" disabled={busy} onClick={runAllDrills}>跑全部演阵</button>
              )}
              <button className="btn ghost" disabled={busy} onClick={() => loadTab(tab)}>刷新本面</button>
            </div>
          </div>

          {tab === '队册廊' && (
            <div className="slot-grid">
              {(catalog?.实例 || []).map((p) => (
                <article className="slot" key={p.编号}>
                  <span className="code">{p.编号}</span>
                  <strong>{p.队名}</strong>
                  <dl>
                    <dt>深度</dt><dd>{p.深度}</dd>
                    <dt>位宽</dt><dd>{p.位宽}</dd>
                    <dt>几乎满线</dt><dd>{p.几乎满线}</dd>
                    <dt>几乎空线</dt><dd>{p.几乎空线}</dd>
                  </dl>
                  <p className="note">{p.说明}</p>
                </article>
              ))}
            </div>
          )}

          {(tab === '水位牌' || tab === '入队席' || tab === '出队席') && (
            <div className="layout-split">
              <LevelGauge level={level?.水位} depth={depthHint} />
              <div>
                <div className="meter-row">
                  <div className="meter">
                    <span className="k">水位</span>
                    <span className="v">{level?.水位 ?? '-'}</span>
                  </div>
                  <div className="meter">
                    <span className="k">{tab === '出队席' ? '空' : '满'}</span>
                    <span className="v">{tab === '出队席' ? (level?.空 ?? '-') : (level?.满 ?? '-')}</span>
                  </div>
                  <div className="meter">
                    <span className="k">仿真</span>
                    <span className={`v ${level?.仿真通过 ? 'ok' : 'bad'}`}>
                      {level?.仿真通过 ? '通过' : '未过/未知'}
                    </span>
                  </div>
                </div>
                <p className="note">
                  {tab === '入队席' && '对照波迹屏里写使能=是的节拍，核对水位是否按入队上升。'}
                  {tab === '出队席' && '对照波迹屏里读使能=是的节拍，核对水位是否按出队下降。'}
                  {tab === '水位牌' && (level?.说明 || '尚未跑仿真时，打开本面会自动取水位。')}
                </p>
              </div>
            </div>
          )}

          {tab === '出队席' && (
            <div className="deck-panel">
              <div className="meter-row">
                <div className="meter">
                  <span className="k">成功出队沿</span>
                  <span className="v">{deck?.出队沿?.length ?? 0}</span>
                </div>
                <div className="meter">
                  <span className="k">保持窗拍数</span>
                  <span className="v">{deck?.保持窗?.length ?? 0}</span>
                </div>
                <div className="meter">
                  <span className="k">读值保持</span>
                  <span className={`v ${deck?.仿真通过 ? 'ok' : 'bad'}`}>
                    {deck?.仿真通过 ? '稳定' : '未过/未知'}
                  </span>
                </div>
              </div>
              {cons && (
                <div className={`verdict ${cons.通过 ? 'ok' : 'bad'}`}>
                  与波迹屏/导出同拍：{cons.通过 ? '一致' : '不一致'}
                </div>
              )}
              <div className="twin">
                <div>
                  <h2 className="sub">成功出队沿</h2>
                  <table className="plain-table">
                    <thead>
                      <tr><th>节拍</th><th>深度档</th><th>读数据</th><th>期望队头</th><th>一致</th></tr>
                    </thead>
                    <tbody>
                      {(deck?.出队沿 || []).slice(-30).map((d) => (
                        <tr key={`deq-${d.节拍}`}>
                          <td>{d.节拍}</td>
                          <td>{d.深度档}</td>
                          <td>{d.读数据}</td>
                          <td>{d.期望}</td>
                          <td><Badge ok={d.一致} text={d.一致 ? '一致' : '漂移'} /></td>
                        </tr>
                      ))}
                      {!(deck?.出队沿 || []).length && (<tr><td colSpan={5}>尚未跑仿真。</td></tr>)}
                    </tbody>
                  </table>
                </div>
                <div>
                  <h2 className="sub">保持窗（含中间写拍）</h2>
                  <p className="note">窗内每拍读值须保持不变；写列标出参与写活动。</p>
                  <table className="plain-table">
                    <thead>
                      <tr><th>节拍</th><th>写</th><th>写数据</th><th>读数据</th><th>期望</th><th>一致</th></tr>
                    </thead>
                    <tbody>
                      {(deck?.保持窗 || []).slice(-40).map((h) => (
                        <tr key={`hold-${h.节拍}`} className={h.写 === '是' ? 'mid-write' : ''}>
                          <td>{h.节拍}</td>
                          <td>{h.写}</td>
                          <td>{h.写数据}</td>
                          <td>{h.读数据}</td>
                          <td>{h.期望}</td>
                          <td><Badge ok={h.一致} text={h.一致 ? '稳' : '改'} /></td>
                        </tr>
                      ))}
                      {!(deck?.保持窗 || []).length && (<tr><td colSpan={6}>尚未跑仿真。</td></tr>)}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {tab === '波迹屏' && (
            <>
              <p className="note">{wave?.摘要}</p>
              {cons && (
                <div className={`verdict ${cons.通过 ? 'ok' : 'bad'}`}>
                  三处同拍：{cons.通过 ? '一致' : '不一致'} · 出队沿 {cons.出队沿一致 ? '一致' : '不一致'} · 保持窗 {cons.保持窗一致 ? '一致' : '不一致'} · 明细 {cons.明细?.length ?? 0} 条
                </div>
              )}
              <div className="wave-board">
                <table>
                  <thead>
                    <tr>
                      <th>节拍</th>
                      <th>深度档</th>
                      <th>写</th>
                      <th>写数据</th>
                      <th>读</th>
                      <th>读数据</th>
                      <th>满</th>
                      <th>空</th>
                      <th>水位</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(wave?.节拍 || []).slice(-60).map((r) => (
                      <tr key={`${r.节拍}-${r.深度档}-${r.写数据}-${r.读数据}`}>
                        <td>{r.节拍}</td>
                        <td>{r.深度档}</td>
                        <td>{r.写使能}</td>
                        <td>{r.写数据}</td>
                        <td>{r.读使能}</td>
                        <td>{r.读数据}</td>
                        <td>{r.满}</td>
                        <td>{r.空}</td>
                        <td>{r.水位}</td>
                      </tr>
                    ))}
                    {!(wave?.节拍 || []).length && (
                      <tr><td colSpan={9}>尚未跑仿真，或节拍为空。</td></tr>
                    )}
                  </tbody>
                </table>
              </div>
              {exportText && <div className="export-box">{exportText}</div>}
            </>
          )}

          {tab === '综合哨' && (
            <>
              {synth && (
                <div className="meter-row">
                  <div className="meter">
                    <span className="k">锁存告警</span>
                    <span className={`v ${synth.锁存告警 ? 'bad' : 'ok'}`}>{synth.锁存告警}</span>
                  </div>
                  <div className="meter">
                    <span className="k">综合耗时</span>
                    <span className="v">{synth.耗时毫秒} ms</span>
                  </div>
                  <div className="meter">
                    <span className="k">读数据保持</span>
                    <span className={`v ${synth.读数据保持?.锁存哨 === '灭' ? 'ok' : 'bad'}`}>
                      {synth.读数据保持?.锁存哨 ?? '-'}
                    </span>
                  </div>
                </div>
              )}
              {cons && (
                <div className={`verdict ${cons.通过 ? 'ok' : 'bad'}`}>
                  三处同拍：{cons.通过 ? '一致' : '不一致'}（明细 {cons.明细?.length ?? 0} 条）
                </div>
              )}
              <table className="plain-table">
                <thead>
                  <tr><th>门闩</th><th>结果</th><th>说明</th></tr>
                </thead>
                <tbody>
                  {limits &&
                    Object.entries(limits).map(([k, g]) => (
                      <tr key={k}>
                        <td>{k}</td>
                        <td><Badge ok={!!g.通过} text={g.通过 ? '通过' : '未过'} /></td>
                        <td>{g.说明}</td>
                      </tr>
                    ))}
                </tbody>
              </table>

              {mutants && (
                <>
                  <h2 className="sub">红态变体（负例须被判红）</h2>
                  <table className="plain-table">
                    <thead>
                      <tr><th>变体</th><th>标题</th><th>判红</th><th>保持窗坏拍</th><th>失败条数</th></tr>
                    </thead>
                    <tbody>
                      {(mutants.变体 || []).map((m) => (
                        <tr key={m.编号}>
                          <td>{m.编号}</td>
                          <td>{m.标题}</td>
                          <td><Badge ok={m.判红} text={m.判红 ? '已判红' : '漏网'} /></td>
                          <td>{m.保持窗坏拍}</td>
                          <td>{m.失败条数}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}

              {round && (
                <div className={`verdict ${round.通过 ? 'ok' : 'bad'}`}>
                  轮次 {round.轮次}：{round.通过 ? '整轮通过' : '有门未过'} · 仿真+{round.仿真递增 ? '是' : '否'} · 综合+{round.综合递增 ? '是' : '否'} · 穿插综合锁存{round.锁存全灭 ? '灭' : '亮'}
                </div>
              )}

              {accept && (
                <>
                  <h2 className="sub">最近验收（{accept.路径 === 'sim' ? '从仿真' : '从导出'}起手）</h2>
                  <table className="plain-table">
                    <thead>
                      <tr><th>项</th><th>结果</th></tr>
                    </thead>
                    <tbody>
                      {Object.entries(accept.逐项 || {}).map(([k, v]) => (
                        <tr key={k}>
                          <td>{k}</td>
                          <td><Badge ok={!!v} text={v ? '通过' : '未过'} /></td>
                        </tr>
                      ))}
                      <tr><td>仿真次数</td><td>{accept.仿真次数}</td></tr>
                      <tr><td>综合次数</td><td>{accept.综合次数}</td></tr>
                    </tbody>
                  </table>
                </>
              )}
              {exportText && <div className="export-box">{exportText}</div>}
            </>
          )}

          {tab === '演阵表' && (
            <div className="twin">
              <table className="plain-table">
                <thead>
                  <tr>
                    <th>编号</th>
                    <th>标题</th>
                    <th>期望</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {drills.map((d) => (
                    <tr key={d.编号}>
                      <td>{d.编号}</td>
                      <td>
                        <div>{d.标题}</div>
                        <div className="note">{d.说明}</div>
                      </td>
                      <td>{d.期望}</td>
                      <td>
                        <button className="btn ghost" disabled={busy} onClick={() => runDrill(d.编号)}>
                          跑演阵
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <div>
                <h2 style={{ margin: '0 0 0.55rem', fontSize: '1.1rem' }}>最近结果</h2>
                {!drillRows.length && <p className="note">尚未跑演阵。</p>}
                <table className="plain-table">
                  <thead>
                    <tr>
                      <th>编号</th>
                      <th>结果</th>
                      <th>说明</th>
                    </tr>
                  </thead>
                  <tbody>
                    {drillRows.map((r, i) => (
                      <tr key={`${r.编号}-${i}`}>
                        <td>{r.编号}</td>
                        <td><Badge ok={!!r.核对通过} text={r.核对通过 ? '通过' : '未过'} /></td>
                        <td>{r.说明}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {tab === '机况条' && status && (
            <div className="meter-row">
              <div className="meter"><span className="k">仿真次数</span><span className="v">{status.仿真次数}</span></div>
              <div className="meter"><span className="k">综合次数</span><span className="v">{status.综合次数}</span></div>
              <div className="meter"><span className="k">演阵次数</span><span className="v">{status.演阵次数}</span></div>
              <div className="meter"><span className="k">进程异常</span><span className="v">{status.进程异常}</span></div>
              <div className="meter">
                <span className="k">仿真器</span>
                <span className={`v ${status.仿真器就绪 ? 'ok' : 'bad'}`}>
                  {status.仿真器就绪 ? '就绪' : '未就绪'}
                </span>
              </div>
              <div className="meter">
                <span className="k">综合器</span>
                <span className={`v ${status.综合器就绪 ? 'ok' : 'bad'}`}>
                  {status.综合器就绪 ? '就绪' : '未就绪'}
                </span>
              </div>
            </div>
          )}

          {flash && <p className="flash">{flash}</p>}
        </main>
      </div>
    </div>
  )
}
