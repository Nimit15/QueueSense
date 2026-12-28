import { useEffect, useState } from 'react'
import { X } from 'lucide-react'
import { api, useCorridorStore } from '../store/useCorridorStore'

type Detection = { label: string; box: number[]; confidence: number; pcu: number }
type Sample = {
  vehicle_count: number | null
  fps?: number
  width: number
  height: number
  jpeg: string
  detections: Detection[]
  backend_mode: string
  inference_ms: number | null
  pcu_sum: number | null
  exit_box_occupancy: number | null
  health: { status: string }
}
const tags: Record<string, string> = {
  two_wheeler: 'Bike',
  three_wheeler: 'Auto',
  hatchback: 'Car',
  sedan: 'Car',
  suv: 'Car',
  muv: 'Car',
  bus: 'Bus',
  mini_bus: 'Bus',
}
function Overlay({ frame: f }: { frame: Sample }) {
  const scale = 312 / f.width
  const placed: number[][] = []
  return (
    <svg
      role="img"
      aria-label="Recorded intersection with live vehicle detection"
      viewBox={'0 0 312 ' + f.height * scale}
    >
      <image width="312" height={f.height * scale} href={'data:image/jpeg;base64,' + f.jpeg} />
      {f.detections.map(({ box, label, confidence }, i) => {
        const [x, y, r, b] = box.map((n) => n * scale)
        const name = tags[label] ?? 'Vehicle'
        const width = name.length * 5.6 + 6
        const tx = Math.min(312 - width, x),
          ty = Math.max(0, y - 12)
        const tag =
          b - y >= 13 && !placed.some(([a, c, w]) => Math.abs(c - ty) < 13 && tx < a + w && tx + width > a)
        if (tag) placed.push([tx, ty, width])
        const ink = name === 'Auto' ? '#ffe27a' : name === 'Bike' ? '#8eeaff' : '#68ffd1'
        return (
          <g key={i}>
            <title>
              {name} · {Math.round(confidence * 100)}%
            </title>
            <rect x={x} y={y} width={r - x} height={b - y} fill="none" stroke={ink} strokeWidth=".9" />
            {tag && (
              <>
                <rect x={tx} y={ty} width={width} height="12" rx="2" fill="#102930" />
                <text x={tx + 3} y={ty + 9.5} fill={ink} fontSize="10" fontWeight="700">
                  {name}
                </text>
              </>
            )}
          </g>
        )
      })}
    </svg>
  )
}
export function CctvPipCard({ close }: { close: () => void }) {
  const offline = useCorridorStore((s) => s.offline)
  const [sample, set] = useState<Sample>()
  const [error, fail] = useState(false)
  useEffect(() => {
    if (offline) return
    const controller = new AbortController()
    let timer = 0
    const samples: number[] = []
    async function poll() {
      const start = performance.now()
      try {
        const res = await fetch(api + 'cctv/frame', { signal: controller.signal, cache: 'no-store' })
        if (!res.ok) throw Error()
        const data = await res.json()
        samples.push(performance.now())
        if (samples.length > 10) samples.shift()
        set({
          ...data,
          fps:
            samples.length > 1
              ? ((samples.length - 1) * 1000) / (samples[samples.length - 1] - samples[0])
              : undefined,
        })
        fail(false)
      } catch {
        fail(true)
      }
      if (!controller.signal.aborted)
        timer = window.setTimeout(poll, Math.max(10, 205 - performance.now() + start))
    }
    poll()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [offline])

  const n = sample?.exit_box_occupancy
  return (
    <aside className="glass sheet pip" aria-label="Recorded road camera">
      <header>
        <h2>Live Road Camera</h2>
        <button aria-label="Close camera" onClick={close}>
          <X />
        </button>
      </header>
      {offline ? (
        <p>Live CCTV feed is available when connected to the FastAPI backend.</p>
      ) : error ? (
        <p>Camera unavailable. Retrying…</p>
      ) : !sample ? (
        <p>Opening camera…</p>
      ) : (
        <>
          <Overlay frame={sample} />
          <div className="line">
            <b>
              {sample.backend_mode === 'synthetic'
                ? 'Backup Preview'
                : sample.inference_ms == null
                  ? 'Vision unavailable'
                  : 'AI Vision Active · ' + (sample.fps?.toFixed(1) ?? '—') + ' fps'}
            </b>
            <small>
              {n == null ? 'Unavailable' : n >= 0.6 ? 'Blocked' : n >= 0.38 ? 'Busy' : 'Road Clear'}
            </small>
          </div>
          <div className="line">
            {sample.vehicle_count == null ? '—' : Math.round(sample.vehicle_count)} Vehicles
            <span>Exit {n == null ? '—' : Math.round(n * 100) + '%'} Full</span>
          </div>
          {n != null && <progress aria-label="Exit occupancy" value={n} max={1} />}
        </>
      )}
    </aside>
  )
}
