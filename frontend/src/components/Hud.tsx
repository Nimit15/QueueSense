import { AnimatePresence } from 'framer-motion'
import { ProofDrawer } from './ProofDrawer'

import { useEffect, useState } from 'react'
import { motion, MotionConfig } from 'framer-motion'
import {
  Ambulance,
  BusFront,
  Focus,
  CarFront,
  CloudFog,
  CloudRain,
  Columns2,
  FileChartColumn,
  PanelTop,
  Pause,
  Play,
  RotateCcw,
  Sun,
  Moon,
  TrafficCone,
  Route,
  VideoOff,
} from 'lucide-react'
import { useCorridorStore as useStore, control } from '../store/useCorridorStore'
const scenarios = [
  ['normal', 'Normal', Route],
  ['peak_rush', 'Peak Rush', CarFront],
  ['exit_blocked', 'Road Blocked', TrafficCone],
  ['ambulance', 'Ambulance', Ambulance],
  ['stalled_bus', 'Broken Bus', BusFront],
  ['camera_outage', 'Camera Lost', VideoOff],
] as const
const weather = [
  ['clear', 'Clear', Sun],
  ['rain', 'Rain', CloudRain],
  ['dense_fog', 'Fog', CloudFog],
] as const
function Active({ id }: { id: string }) {
  return (
    <motion.span
      className="active"
      layoutId={id}
      transition={{ type: 'spring', stiffness: 410, damping: 36 }}
    />
  )
}
function Controls() {
  const caution = useStore((s) => s.right.flashing_amber)
  const safe = useStore((s) => s.right.kpis?.watchdog_fallback)
  const offline = useStore((s) => s.offline)
  const live = useStore((s) => s.live),
    mode = useStore((s) => s.mode),
    split = useStore((s) => s.split),
    busy = useStore((s) => s.busy)
  const singleFixed = !split && mode === 'normal_fixed'
  const statusLabel = !live
    ? 'Connecting'
    : split
      ? offline
        ? 'Interactive'
        : 'Live'
      : singleFixed
        ? 'Normal · Fixed Timer'
        : caution
          ? 'Flashing Amber'
          : safe
            ? 'Backup Timer'
            : offline
              ? 'Interactive'
              : 'Live'
  const dotLive = live && (split || singleFixed || (!safe && !caution))
  return (
    <div className="glass controls">
      <strong>
        <svg width="26" height="26" viewBox="0 0 28 28" aria-hidden>
          <path
            d="M20 22a10 10 0 1 1 2-2l4 4"
            stroke="var(--accent)"
            strokeWidth="4"
            fill="none"
            strokeLinecap="round"
          />
          <path
            d="M9 15h3l2-5 2 7 2-4h2"
            fill="none"
            stroke="var(--accent)"
            strokeWidth="2"
            strokeLinejoin="round"
          />
        </svg>
        <span>
          QueueSense
          <small>
            <i className={dotLive ? 'live' : ''} />
            {statusLabel}
          </small>
        </span>
      </strong>
      <div className="segment">
        {['Normal', 'Smart AI'].map((label, i) => {
          const value = i ? 'queuesense_v2' : 'normal_fixed'
          return (
            <button
              key={value}
              aria-label={label}
              disabled={!live || busy || split}
              aria-pressed={mode === value && !split}
              onClick={() => control({ mode: value })}
            >
              {mode === value && !split && <Active id="mode" />}
              {i ? (
                <>
                  Smart<span className="ai"> AI</span>
                </>
              ) : (
                label
              )}
            </button>
          )
        })}
      </div>
      <button
        aria-label={split ? 'Single View' : 'Compare Side-by-Side'}
        className="split"
        disabled={!live}
        onClick={() => useStore.setState({ split: !split })}
      >
        {split ? <PanelTop /> : <Columns2 />}
        <span>{split ? 'Single View' : 'Compare Side-by-Side'}</span>
      </button>
    </div>
  )
}
function Dock() {
  const dark = useStore((s) => s.theme === 'dark')
  const theme = dark ? 'light' : 'dark'
  const scenario = useStore((s) => s.right.scenario),
    paused = useStore((s) => s.right.paused),
    current = useStore((s) => s.right.weather),
    disabled = useStore((s) => !s.live || s.busy)
  const bus = useStore((s) => s.right.broken_bus)
  const lost = useStore((s) => s.right.camera_lost)
  const ambulance = useStore((s) => s.right.vehicles.some((v) => v.kind === 'ambulance'))
  const view = useStore((s) => s.view)
  const nextView = ['Intersection 1', 'Intersection 2', 'Full Road'][view]
  const index = Math.max(
    0,
    weather.findIndex(([key]) => current === key),
  )
  const [, label, Icon] = weather[index]
  return (
    <fieldset disabled={disabled} className="glass dock">
      {scenarios.map(([value, name, Symbol]) => {
        const on =
          value === 'ambulance'
            ? ambulance
            : value === 'stalled_bus'
              ? bus
              : value === 'camera_outage'
                ? lost
                : value === scenario
        return (
          <button
            key={value}
            aria-label={name}
            title={name}
            aria-pressed={on}
            onClick={() =>
              control(
                value === 'ambulance'
                  ? { ambulance: true }
                  : value === 'stalled_bus'
                    ? { broken_bus: !bus }
                    : value === 'camera_outage'
                      ? { camera_lost: !lost }
                      : { scenario: value, reset: true },
              )
            }
          >
            {on && <Active id={value} />}
            <Symbol />
            <span>{name}</span>
          </button>
        )
      })}
      <hr />
      <button
        title="Cycle weather"
        aria-label={'Weather: ' + label}
        onClick={() => control({ weather: weather[(index + 1) % 3][0] })}
      >
        <Icon />
        <span>{current ? label : '—'}</span>
      </button>
      <button
        title={dark ? 'Day' : 'Night'}
        aria-label={dark ? 'Day' : 'Night'}
        onClick={() => {
          useStore.setState({ theme })
          localStorage.setItem('theme', theme)
        }}
      >
        {dark ? <Sun /> : <Moon />}
        <span>{dark ? 'Day' : 'Night'}</span>
      </button>
      <hr />
      <button
        title={paused ? 'Play' : 'Pause'}
        aria-label={paused ? 'Play' : 'Pause'}
        onClick={() => control({ paused: !paused })}
      >
        {paused ? <Play /> : <Pause />}
      </button>
      <button title="Reset" aria-label="Reset" onClick={() => control({ reset: true })}>
        <RotateCcw />
      </button>
      <button
        title={'Recenter · ' + nextView}
        aria-label={'Recenter · ' + nextView}
        onClick={() => useStore.setState((s) => ({ view: (s.view + 1) % 3, recenter: s.recenter + 1 }))}
      >
        <Focus />
      </button>
    </fieldset>
  )
}
function Telemetry() {
  const [panel, setPanel] = useState('')
  const close = () => setPanel('')
  useEffect(() => {
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPanel('')
    }
    window.addEventListener('keydown', escape)
    return () => window.removeEventListener('keydown', escape)
  }, [])
  const split = useStore((s) => s.split),
    fixed = useStore((s) => s.mode === 'normal_fixed')
  const side = split || !fixed ? 'right' : 'left'
  const wait = useStore((s) => s[side].kpis?.avg_wait_s.toFixed(1))
  const cleared = useStore((s) => s[side].kpis?.cleared_vehicles)
  const locks = useStore((s) => s[side].kpis?.box_lock_count)
  const error = useStore((s) => s.error),
    live = useStore((s) => s.live)
  return (
    <>
      <div
        className={'glass telemetry' + (split ? ' compact' : '')}
        aria-label={side === 'right' ? 'QueueSense results' : 'Normal results'}
      >
        {!split && (
          <>
            {' '}
            <div>
              <span className="average">Avg </span>Wait<b>{wait ? wait + ' s' : '—'}</b>
            </div>
            <div>
              Passed<b>{cleared ?? '—'}</b>
            </div>
            <div>
              Blocked<b className={side === 'right' && locks === 0 ? 'good' : ''}>{locks ?? '—'}</b>
            </div>
            <hr />
          </>
        )}
        <button
          aria-label="Details"
          title="Details"
          aria-expanded={!!panel}
          onClick={() => setPanel(panel ? '' : 'Details')}
        >
          <FileChartColumn />
        </button>
        {(!live || error) && <output>{!live ? 'Connecting…' : 'Control failed. Try again.'}</output>}
      </div>
      {split && (
        <div className="comparison">
          <Compare side="left" />
          <Compare side="right" />
          <Divider />
        </div>
      )}

      <AnimatePresence>{panel === 'Details' && <ProofDrawer close={close} />}</AnimatePresence>
    </>
  )
}
function Divider() {
  const label = useStore(({ left, right, fuel_saved_ml: fuel }) => {
    if (left.kpis && right.kpis && left.time_s === right.time_s) {
      const fewer = left.kpis.box_lock_count - right.kpis.box_lock_count
      if (fewer > 0) return fewer + (fewer === 1 ? ' Fewer Blocked Crossing' : ' Fewer Blocked Crossings')
      const fixed = left.kpis.cleared_vehicles
      const smart = right.kpis.cleared_vehicles
      // Identical elapsed time makes the counts comparable as flow rates.
      const gain = fixed > 0 ? Math.round(100 * (smart / fixed - 1)) : 0
      if (gain > 0) return gain + '% Faster Traffic'
      if (fuel != null && fuel >= 0.1) return fuel.toFixed(1) + ' ml Fuel Saved'
    }
    return 'Live Sync · Measuring'
  })
  return (
    <small title="Compared with Normal Signal · Traffic flow measured in vehicles passed per second · Fuel estimated from idle time">
      {label}
    </small>
  )
}
function Compare({ side }: { side: 'left' | 'right' }) {
  const k = useStore((s) => s[side].kpis)
  const safetyTag = useStore((s) => {
    if (side !== 'right') return 'Fixed 30s Timer'
    const f = s.right
    if (f.flashing_amber) return 'Flashing Amber'
    if (f.kpis?.watchdog_fallback) return 'Safe Backup Timer'
    if (f.junctions.J1?.sensor_health === 'PEER_ASSISTED' || f.junctions.J2?.sensor_health === 'PEER_ASSISTED') {
      return 'Neighbor Assist'
    }
    return ''
  })
  return (
    <span>
      {side === 'left' ? 'Normal Signal' : 'QueueSense Smart'}
      {safetyTag && <em>{safetyTag}</em>}
      <em>
        Avg Wait {k ? k.avg_wait_s.toFixed(1) + ' s' : '—'} · Passed {k?.cleared_vehicles ?? '—'} · Blocked{' '}
        {k?.box_lock_count ?? '—'}
      </em>
    </span>
  )
}
export function Hud() {
  useEffect(() => {
    const action = (e: KeyboardEvent) => {
      if (e.repeat || e.metaKey || e.ctrlKey || e.altKey || e.shiftKey ||
        (e.target instanceof Element && e.target.closest('input,textarea,select,[contenteditable], [role=textbox]'))) return
      const key = e.key.toLowerCase()
      if (key === ' ' && e.target instanceof HTMLButtonElement && e.target.matches(':focus-visible')) return
      const buttons = document.querySelectorAll<HTMLButtonElement>('.dock button')
      const index = /^[1-6]$/.test(key) ? Number(key) - 1 : ({ t: 7, ' ': 8, r: 9 } as Record<string, number>)[key]
      const button = key === 'c' ? document.querySelector<HTMLButtonElement>('.controls .split') : buttons[index]
      if (button) {
        e.preventDefault()
        button.click()
      }
    }
    window.addEventListener('keydown', action)
    return () => window.removeEventListener('keydown', action)
  }, [])
  return (
    <MotionConfig reducedMotion="user">
      <Controls />
      <Dock />
      <Telemetry />
    </MotionConfig>
  )
}
