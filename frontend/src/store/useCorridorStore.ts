import { createContext, useContext } from 'react'
import { create } from 'zustand'

export type Vehicle = {
  id: number
  kind: 'car' | 'two_wheeler' | 'auto' | 'bus' | 'ambulance'
  x: number
  z: number
  heading: number
  length: number
  width: number
  speed: number
  acceleration: number
  blinker: 'left' | 'right' | null
  stalled: boolean
}

export type Frame = {
  run_id?: string
  system_stopped?: boolean
  flashing_amber?: boolean
  restoring?: boolean
  alerts?: { alert_id: string; title: string; summary: string; sim_time_s: number; junction_id: string }[]
  safety?: Record<string, number>
  camera_lost?: boolean
  broken_bus?: boolean
  stalled_bus?: { x: number; z: number } | null
  camera_ok?: boolean
  time_s: number
  seed: number
  mode: string
  scenario: string
  weather: string
  paused: boolean
  vehicles: Vehicle[]
  junctions: Record<
    string,
    {
      phase: string
      elapsed: number
      fixed_countdown_s?: number | null
      amber_countdown_s?: Record<string, number | null>
      clearing_crossing?: boolean
      pedestrian: boolean
      sensor_health: string
      crosswalks: Record<
        string,
        { waiting: boolean; crossing: boolean; progress: number; walk_signal: boolean }
      >
      mmu_trip: boolean
      manual: string | null
      exit_box_occupancy: Record<string, number | null>
    }
  >
  receipts: Record<
    string,
    {
      regime: string
    }
  >
  kpis?: {
    avg_wait_s: number
    cleared_vehicles: number
    box_lock_count: number
    emergency_stage: string
    watchdog_fallback: boolean
  }
}

const empty: Frame = {
  time_s: 0,
  seed: 0,
  mode: '',
  scenario: '',
  weather: '',
  paused: false,
  vehicles: [],
  junctions: {},
  receipts: {},
}

export const useCorridorStore = create(() => ({
  theme: (localStorage.getItem('theme') === 'dark' ? 'dark' : 'light') as 'dark' | 'light',
  fuel_saved_ml: null as number | null,
  co2_saved_g: null as number | null,
  left: empty,
  right: empty,
  mode: '',
  live: false,
  offline: false,
  view: 0,
  recenter: 0,
  split: false,
  busy: false,
  error: false,
}))

export const Pane = createContext<'left' | 'right'>('right')

export function usePane() {
  const side = useContext(Pane)
  return () => useCorridorStore.getState()[side]
}

export const api = '/api/'
export type Change = Partial<
  Pick<Frame, 'mode' | 'scenario' | 'weather' | 'paused' | 'camera_lost' | 'broken_bus'>
> & { reset?: boolean; ambulance?: boolean }

let local: ReturnType<typeof import('./mirror').mirror> | undefined

export function localOverride(phase: string | null) {
  local?.override(phase)
}

export function localCrash() {
  local?.crashVision()
}

export function localStop(stop: boolean) {
  local?.setStop(stop)
}

export async function control(body: Change) {
  const store = useCorridorStore
  if (local) return local.control(body)
  if (store.getState().busy) return
  store.setState({ busy: true, error: false })
  try {
    const result = await fetch(api + 'control', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, view: 'split' }),
    })
    if (!result.ok) throw Error()
    store.setState(await result.json())
  } catch {
    store.setState({ error: true })
  } finally {
    store.setState({ busy: false })
  }
}

export function connect() {
  let socket: WebSocket | undefined,
    closed = false
  let retryTimer = 0,
    delay = 500,
    connected = false

  function retry() {
    if (closed) return
    useCorridorStore.setState({ live: false })
    retryTimer = window.setTimeout(open, delay)
    delay = Math.min(delay * 2, 15000)
  }

  async function fallback() {
    const { mirror } = await import('./mirror')
    if (!closed && !local) local = mirror(useCorridorStore.setState)
  }

  async function open() {
    try {
      // Static hosts also serve the index, without the live server's header.
      const res = await fetch('/', { method: 'HEAD', signal: AbortSignal.timeout(4000) })
      if (!res.ok) return connected ? retry() : fallback()
      if (res.headers.get('X-QueueSense') !== 'live') return connected ? retry() : fallback()
      connected = true
      if (closed) return
      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
      socket = new WebSocket(protocol + '//' + window.location.host + '/ws/corridor?view=split')
      socket.onmessage = (event) => {
        delay = 500
        if (closed) return
        try {
          useCorridorStore.setState({ ...JSON.parse(event.data), live: true, offline: false })
        } catch {
          // Ignore malformed frames rather than crashing the view.
        }
      }
      socket.onclose = retry
    } catch {
      if (connected) return retry()
      void fallback()
    }
  }

  void open()
  return () => {
    closed = true
    clearTimeout(retryTimer)
    socket?.close()
    local?.stop()
    local = undefined
  }
}
