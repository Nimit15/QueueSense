import { useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import { X, ShieldCheck } from 'lucide-react'
import { api, localOverride, useCorridorStore as useStore, type Frame } from '../store/useCorridorStore'

function useEvidence() {
  const offline = useStore((s) => s.offline)
  const [data, set] = useState<Evidence | null>()
  useEffect(() => {
    const abort = new AbortController()
    async function load() {
      if (!offline) {
        try {
          const res = await fetch(api + 'benchmarks?include_costs=true', {
            signal: AbortSignal.any([abort.signal, AbortSignal.timeout(5000)]),
          })
          if (res.ok) {
            const reports = await res.json()
            if (reports?.benchmark_summary?.training && reports.bom) {
              if (!abort.signal.aborted) set(reports)
              return
            }
          }
        } catch {
          // Static hosts and disconnected sessions can use the bundled reports.
        }
      }
      if (abort.signal.aborted) return
      try {
        const reports = await import('../data/verifiedBenchmarks.json')
        if (!abort.signal.aborted) set(reports.default)
      } catch {
        if (!abort.signal.aborted) set(null)
      }
    }
    void load()
    return () => abort.abort()
  }, [offline])
  return data
}
function Decisions({ frame: f }: { frame: Frame }) {
  const s = f.safety
  const offline = useStore((s) => s.offline)
  if (!s) return <p>Waiting for the signals…</p>
  const safe = Object.values(f.junctions).every((j) => !j.mmu_trip)
  return (
    <>
      <b className={safe ? 'shield' : 'danger shield'}>
        <ShieldCheck size={18} />
        {offline
          ? 'Offline simulation'
          : safe
            ? 'Safety Check: No Conflicting Greens'
            : 'Safety stop in effect'}
      </b>
      {Object.entries(f.junctions).map(([id, j]) => {
        const green = j.phase.endsWith('GREEN')
        const yellow = j.phase.endsWith('YELLOW')
        const road = j.phase.startsWith('EW') ? 'Main Road' : 'Side Road'
        const action = j.phase === 'FLASHING_AMBER' ? 'Caution · Proceed Carefully' : j.clearing_crossing ? 'Holding all-red 1s longer so a late vehicle clears the crossing safely.' : green
          ? road + ' has green.'
          : yellow
            ? road + ' is on yellow.'
            : 'All directions are red while the crossing clears.'
        const reason = j.manual
          ? 'An officer is controlling the lights.'
          : f.kpis?.watchdog_fallback
            ? 'The backup timer is running.'
            : j.sensor_health === 'PEER_ASSISTED'
              ? 'Intersection 2 is sharing its camera view.'
              : f.receipts[id].regime === 'BLOCKED' && j.phase === 'NS_GREEN'
                ? 'Main Road stays red because the road ahead is full.'
                : j.pedestrian
                  ? 'People have time to cross.'
                  : ''
        const timers: [string, number, boolean][] = [
          ['Min Green', s.min_green_s, green],
          ['Max Green', s.max_green_s, green],
          ['Yellow Safety', s.yellow_s, yellow],
          ['All-Red Pause', s.all_red_s, j.phase.endsWith("ALL_RED")],
        ]
        return (
          <section key={id}>
            <h3>Intersection {id.slice(1)}</h3>
            <p>
              {action} {reason}
            </p>
            {timers.map(([label, max, on]) => (
              <label key={label}>
                {label}
                <progress value={on ? Math.min(max, j.elapsed) : 0} max={max} />
                <span>
                  {on ? Math.min(max, j.elapsed).toFixed(1) + ' / ' : ''}
                  {max} s
                </span>
              </label>
            ))}
          </section>
        )
      })}
    </>
  )
}
type Row = { box_lock_steps: number; max_continuous_spillback_s: number; mean_wait_s: number }
type Group = { seeds: number[]; bottleneck: Record<string, Row> }
type Evidence = {
  benchmark_summary: Record<'training' | 'heldout', Group>
  emergency_flush_summary: { rows: Record<string, { ambulance_travel_time_s: number }> }
  shadow_replay_summary: { scenarios: { bottleneck: { A: { one_step_avoided_seconds: number } } } }
  vision_calibration: { frames: number; onnx_cpu_ms_per_frame: number }
  stalled_bus_summary: { rows: { queuesense_v2: { mean_wait_s: number } } }
  weather_resilience: { false_clear_under_whiteout: number; frames: number }
  passport_sumo_v3: { checks: Record<string, boolean> }
  bom: { iccc_software: number; edge_box: number; atcs: number }
}
function Proof() {
  const data = useEvidence()
  if (!data) return <p>{data === null ? 'Results unavailable. Reopen to retry.' : 'Loading results…'}</p>
  const { benchmark_summary: summary, vision_calibration: v, bom } = data
  const rows = summary?.training?.bottleneck
  if (!rows?.C || !rows?.S) return <p>Comparison unavailable.</p>
  const runs = [summary.training, summary.heldout].reduce(
    (sum, g) =>
      sum +
      (g
        ? Object.entries(g).reduce(
            (n, [key, values]) =>
              n + (['overall', 'seeds'].includes(key) ? 0 : Object.keys(values).length * g.seeds.length),
            0,
          )
        : 0),
    0,
  )
  const checks = Object.values(data.passport_sumo_v3?.checks ?? {})
  const flush = data.emergency_flush_summary?.rows
  const faster =
    (flush?.no_preemption?.ambulance_travel_time_s ?? NaN) -
    (flush?.queuesense_downstream_flush?.ambulance_travel_time_s ?? NaN)
  const wasted = data.shadow_replay_summary?.scenarios?.bottleneck?.A?.one_step_avoided_seconds
  const blocked = 100 * (1 - rows.S.box_lock_steps / rows.C.box_lock_steps)
  const gridlock = 100 * (1 - rows.S.max_continuous_spillback_s / rows.C.max_continuous_spillback_s)
  function change(n: number, unit: string, better: string, worse: string, digits = 1) {
    return (
      <p>
        <b>{Number.isFinite(n) ? Math.abs(n).toFixed(digits) + unit : '—'}</b> {n < 0 ? worse : better}
      </p>
    )
  }
  return (
    <>
      <h3>When the road is blocked</h3>
      <div className="impact">
        {change(blocked, '%', 'Less time blocking crossings', 'More time blocking crossings')}
        {change(gridlock, '%', 'Shorter gridlock', 'Longer gridlock', 0)}
        {change(faster, ' s', 'Faster ambulance', 'Slower ambulance')}
        <p>
          <b>{wasted == null ? '—' : Math.round(wasted).toLocaleString('en-IN') + ' s'}</b> Green time that
          could be saved
        </p>
      </div>
      <small>
        Crossings compared with signals that favour longer queues. Ambulance times compared with no priority.
        Green time is a replay estimate.
      </small>
      <h3>Estimated costs</h3>
      {(
        [
          ['Software', bom?.iccc_software],
          ['Roadside computer', bom?.edge_box],
          ['Older signal system', bom?.atcs],
        ] as const
      ).map(([label, cost]) => (
        <div className="line" key={label}>
          {label}
          <b>
            {cost == null ? '—' : '₹' + (cost >= 1e7 ? cost / 1e7 + ' Cr' : cost.toLocaleString('en-IN'))}
          </b>
        </div>
      ))}
      <details>
        <summary>Technical Standards</summary>
        <p>SUMO {runs || '—'}-run matrix · Training bottleneck, S vs C</p>
        <p>IISc UVH-26 ONNX · {v?.frames ?? '—'} frames</p>
        <p>ONNX CPU · {v?.onnx_cpu_ms_per_frame?.toFixed(1) ?? '—'} ms per frame</p>
        <p>Stalled bus · {data.stalled_bus_summary?.rows.queuesense_v2.mean_wait_s.toFixed(1) ?? '—'} s mean wait</p>
        {data.weather_resilience && (
          <p>Whiteout · {(100 * data.weather_resilience.false_clear_under_whiteout).toFixed(1)}% false clears across {data.weather_resilience.frames} frames</p>
        )}
        <p>IRC:106 / SP:88 · C-DAC Wi-TraC</p>
        <p>{checks.length ? checks.filter(Boolean).length + '/' + checks.length : '—'} Readiness Passport</p>
      </details>
    </>
  )
}
function Operations({ frame: f }: { frame: Frame }) {
  const offline = useStore((s) => s.offline)
  const smartReady = useStore((s) => s.right.flashing_amber)
  const log = f.alerts
  const [busy, set] = useState(false)
  const [error, fail] = useState(false)
  const safe = f.kpis?.watchdog_fallback
  async function send(action?: string, phase?: string) {
    if (offline) return localOverride(phase ?? (action === 'ALL_RED_HOLD' ? 'ALL_RED' : null))
    set(true)
    fail(false)
    try {
      const res = await fetch(api + (action?.startsWith('system-') ? 'fault/' + action : action ? 'police-override' : 'fault/vision-crash'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, phase }),
      })
      if (!res.ok) throw Error()
    } catch {
      fail(true)
    } finally {
      set(false)
    }
  }

  const controls = [
    ['Main Road Green', 'FORCE_PHASE', 'EW_GREEN'],
    ['Side Road Green', 'FORCE_PHASE', 'NS_GREEN'],
    ['Hold All Red', 'ALL_RED_HOLD'],
    [f.mode === 'normal_fixed' ? 'Back to Normal' : 'Back to Smart Mode', 'RELEASE_TO_AUTO'],
  ]
  return (
    <>
      {offline ? (
        <p>Camera checks need a live connection.</p>
      ) : (
        <>
          {' '}
          <h3>Safety tests</h3>
          <section>
            <p>Test the backup timer or stop both intersections. Full stop resumes the simulation to clear traffic.</p>
            <div className="police">
            <button
              disabled={busy || f.system_stopped || safe || !f.camera_ok || f.paused || f.weather !== 'clear'}
              onClick={() => send()}
            >
              Test Auto-Recovery
            </button>
            <button disabled={busy || (f.system_stopped && (!f.flashing_amber || !smartReady))}
              onClick={() => send(f.system_stopped ? 'system-restore' : 'system-stop')}>
              {f.flashing_amber && smartReady ? 'Restore Smart Mode' : f.system_stopped ? 'Clearing traffic…' : 'Test Full Stop'}
            </button>
            </div>
            {(!f.system_stopped && (safe || f.paused || f.weather !== 'clear')) && (
              <small>Resume in clear weather with a working camera to test recovery.</small>
            )}
          </section>
        </>
      )}
      <h3>Officer controls</h3>
      <p>The lights still turn yellow and then red before traffic moves.</p>
      <fieldset disabled={busy || f.system_stopped || !f.kpis} className="police">
        {controls.map(([name, action, phase]) => (
          <button
            key={name}
            aria-pressed={
              !!f.kpis && f.junctions.J1.manual === (phase ?? (action === 'ALL_RED_HOLD' ? 'ALL_RED' : null))
            }
            onClick={() => send(action, phase)}
          >
            {name}
          </button>
        ))}
      </fieldset>
      {error && <p role="alert">Command failed. Check the camera and try again.</p>}
      <h3>Safety Activity Log</h3>
      {!log?.length ? (
        <p>{offline ? 'Live records unavailable.' : log ? 'No events yet.' : 'Waiting for updates…'}</p>
      ) : (
        <ol>
          {log.map((a) => (
            <li key={a.alert_id}>
              <div className="line">
                <b>{a.title}</b>
                <small>
                  {a.junction_id === 'Corridor' ? 'Corridor' : 'Intersection ' + a.junction_id.slice(1)} · {a.sim_time_s.toFixed(2)} s
                </small>
              </div>
              {a.summary}
            </li>
          ))}
        </ol>
      )}
    </>
  )
}
export function ProofDrawer({ close }: { close: () => void }) {
  const mobile = window.matchMedia('(max-width:767px)').matches
  const away = mobile ? { y: '110%' } : { x: '110%' }
  const [tab, select] = useState(0)
  const frame = useStore((s) => (s.mode === 'normal_fixed' ? s.left : s.right))
  return (
    <motion.aside
      aria-label="System Details"
      className="glass sheet drawer"
      initial={away}
      animate={{ x: 0, y: 0 }}
      exit={away}
      transition={{ duration: 0.26, ease: [0.2, 0.8, 0.25, 1] }}
    >
      <header>
        <h2>System Details</h2>
        <button aria-label="Close details" onClick={close}>
          <X />
        </button>
      </header>
      <nav className="segment">
        {['Live Actions', 'Impact & Cost', 'Manual & Safety'].map((name, i) => (
          <button key={name} aria-pressed={tab === i} onClick={() => select(i)}>
            {name}
          </button>
        ))}
      </nav>
      <div className="scroll" key={tab}>
        {tab === 0 ? (
          <Decisions frame={frame} />
        ) : tab === 1 ? (
          <Proof />
        ) : (
          <Operations key={frame.run_id} frame={frame} />
        )}
      </div>
    </motion.aside>
  )
}
