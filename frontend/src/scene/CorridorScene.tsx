import { Canvas, useFrame, useThree } from '@react-three/fiber'
import { OrbitControls } from '@react-three/drei/core/OrbitControls.js'
import { Vector3 } from 'three'
import type { RefObject } from 'react'
import { ACESFilmicToneMapping, Fog, MathUtils, Group } from 'three'
import { useState, useLayoutEffect, useEffect, useRef, memo } from 'react'
import { Pedestrians } from './Pedestrians'
import { StaticPass } from './StaticPass'
import { DaylightLighting } from './DaylightLighting'
import { IndianFleet } from './IndianFleet'
import { JunctionSignals } from './JunctionSignals'
import { Pane, useCorridorStore, usePane } from '../store/useCorridorStore'

const rain = new Float32Array(1800 * 6)
for (let i = 0; i < 1800; i++) {
  const x = ((i * 71.29) % 188) - 94,
    y = (i * 4.136) % 46,
    z = ((i * 16.273) % 154) - 77
  rain.set([x, y, z, x + 0.54, y - 1.48, z], 6 * i)
}
function Rain() {
  const drops = useRef<Group>(null!)
  const frame = usePane()
  useFrame(() => {
    const { time_s, weather } = frame()
    drops.current.visible = weather === 'rain'
    drops.current.position.y = -((time_s * 14) % 23)
  })
  return (
    <group ref={drops}>
      <lineSegments>
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" args={[rain, 3]} />
        </bufferGeometry>
        <lineBasicMaterial color="#eef7ff" transparent opacity={0.44} depthWrite={false} />
      </lineSegments>
    </group>
  )
}
function Atmosphere({ split }: { split: boolean }) {
  const night = useCorridorStore((s) => s.theme === 'dark')
  const fog = useRef<Fog>(null!)
  const camera = useThree((s) => s.camera)
  const portrait = useThree((s) => s.size.width < s.size.height * 0.85)
  const stacked = useThree(
    (s) => split && s.size.width < 768 && window.innerHeight > window.innerWidth && window.innerWidth < 768,
  )
  const view = useCorridorStore((s) => s.view)
  const reset = useCorridorStore((s) => s.recenter)
  const controls = useRef<React.ComponentRef<typeof OrbitControls>>(null)
  const moving = useRef(true)
  const initialized = useRef(false)
  const goal = useRef(new Vector3())
  const target = useRef(new Vector3())
  const zoom = useThree((s) =>
    Math.min(
      s.size.width / (stacked ? 126 : portrait ? 78 : split ? 103 : 150),
      s.size.height / (stacked ? 131 : portrait ? 163 : split ? 126 : 90),
    ),
  )
  useLayoutEffect(() => {
    target.current.set(view === 1 ? -42 : view === 2 ? 42 : 0, 0, split && !stacked && !portrait ? -11 : 0)
    goal.current
      .fromArray(
        stacked ? [34, 187, 105] : portrait ? [144, 169, 32] : split ? [127, 165, 76] : [54, 166, 131],
      )
      .add(target.current)
    moving.current = true
  }, [zoom, split, portrait, stacked, view, reset])
  useFrame((_, dt) => {
    if (!moving.current) return
    const end = zoom * (view ? 1.85 : 1)
    const k =
      window.matchMedia('(prefers-reduced-motion: reduce)').matches || !initialized.current
        ? 1
        : 1 - Math.exp(-9 * dt)
    const done = camera.position.distanceTo(goal.current) < 0.03 && Math.abs(camera.zoom - end) < 0.003
    camera.position.lerp(goal.current, done ? 1 : k)
    camera.zoom += (end - camera.zoom) * (done ? 1 : k)
    const orbit = controls.current
    if (orbit) {
      orbit.target.lerp(target.current, done ? 1 : k)
      orbit.update()
    } else camera.lookAt(target.current)
    camera.updateProjectionMatrix()
    initialized.current = true
    moving.current = !done
  })
  const frame = usePane()
  useFrame((_, dt) => {
    const { weather } = frame()
    const dense = weather === 'dense_fog',
      wet = weather === 'rain'
    fog.current.near = MathUtils.damp(fog.current.near, dense ? (split ? 220 : 211) : wet ? 182 : 209, 3, dt)
    fog.current.far = MathUtils.damp(fog.current.far, dense ? (split ? 290 : 275) : wet ? 382 : 550, 3, dt)
  })
  return (
    <>
      <fog ref={fog} attach="fog" args={[night ? '#162033' : '#EEF2F6', 209, 550]} />
      {!split && (
        <OrbitControls
          ref={controls}
          onStart={() => {
            moving.current = false
          }}
          enableDamping
          dampingFactor={0.09}
          enablePan={false}
          minZoom={zoom * 0.82}
          maxZoom={zoom * 4}
          minPolarAngle={0.15}
          maxPolarAngle={1.05}
        />
      )}
    </>
  )
}
type Anchor = { anchor: RefObject<HTMLElement | null> }
function ProjectEvent({ anchor }: Anchor) {
  const frame = usePane()
  const point = useRef(new Vector3())
  useFrame(({ camera, size }) => {
    const el = anchor.current
    if (!el || !el.textContent) return
    const f = frame()
    const bus = el.textContent.startsWith('Broken') ? f.stalled_bus : null
    const j1Holding =
      f.mode === 'queuesense_v2' &&
      (f.receipts.J1?.regime === 'BLOCKED' || (f.junctions.J1?.exit_box_occupancy?.west ?? 0) >= 0.75) &&
      !f.junctions.J1?.manual
    const anchorX =
      el.textContent === 'Clearing Ahead' ||
      (el.textContent === 'Clearing Crossing' && f.junctions.J2?.clearing_crossing) ||
      (el.textContent === 'Road Full · Holding' && !j1Holding)
        ? 42
        : -42
    const p = point.current.set(bus?.x ?? anchorX, bus ? 3.6 : 6, bus?.z ?? 0).project(camera)
    if (!Number.isFinite(p.x) || !Number.isFinite(p.y)) {
      el.style.visibility = 'hidden'
      return
    }
    const split = useCorridorStore.getState().split
    const mobile = window.innerWidth < 768
    const stacked = mobile && split && window.innerHeight > window.innerWidth
    const top = stacked
      ? el.parentElement?.previousElementSibling
        ? 92
        : 145
      : split
        ? 195
        : mobile
          ? 145
          : 118
    const half = el.offsetWidth / 2 + 6
    el.style.visibility = Math.abs(p.x) > 1 || Math.abs(p.y) > 1 ? 'hidden' : 'visible'
    el.style.transform =
      'translate(' +
      Math.min(size.width - half, Math.max(half, ((1 + p.x) * size.width) / 2)) +
      'px,' +
      Math.min(
        size.height - (stacked && !el.parentElement?.previousElementSibling ? 42 : 100),
        Math.max(top, ((1 - p.y) * size.height) / 2 - 31),
      ) +
      'px) translate(-50%,-50%)'
  })
  return null
}
function EventChip({ side, anchor }: Anchor & { side: 'left' | 'right' }) {
  const event = useCorridorStore((s) => {
    const f = s[side]
    const isSmart = f.mode === 'queuesense_v2'
    if (!isSmart) {
      return f.stalled_bus ? 'Broken Bus' : ''
    }
    const { kpis, receipts, junctions } = f
    if (junctions.J1?.phase === 'FLASHING_AMBER' || junctions.J2?.phase === 'FLASHING_AMBER') return 'Caution · Flashing Amber'
    if (junctions.J1?.clearing_crossing || junctions.J2?.clearing_crossing) return 'Clearing Crossing'
    if (f.system_stopped || f.restoring) return 'Clearing traffic'
    if (kpis?.watchdog_fallback) return 'Safe Backup Timer'
    if (junctions.J1?.sensor_health === 'PEER_ASSISTED' || junctions.J2?.sensor_health === 'PEER_ASSISTED') return 'Neighbor Assist'
    if (kpis?.emergency_stage === 'FLUSHING_J2') return 'Clearing Ahead'
    if (kpis?.emergency_stage === 'CORRIDOR_CLEAR') return 'Green Path Open'
    const j1Holding =
      (receipts.J1?.regime === 'BLOCKED' || (junctions.J1?.exit_box_occupancy?.west ?? 0) >= 0.75) &&
      !junctions.J1?.manual
    const j2Holding =
      (receipts.J2?.regime === 'BLOCKED' || (junctions.J2?.exit_box_occupancy?.west ?? 0) >= 0.75) &&
      !junctions.J2?.manual
    if (f.stalled_bus) return 'Broken Bus · Rerouting'
    if (kpis?.emergency_stage === 'RECOVERY') return 'Resuming Normal'
    if ((j1Holding || j2Holding) && !kpis?.watchdog_fallback) return 'Road Full · Holding'
    return ''
  })
  return (
    <strong
      ref={anchor}
      className={'event ' + (event.startsWith('Road') ? 'gate' : /^(Safe|Caution|Clearing Crossing|Neighbor)/.test(event) ? 'safe' : '')}
    >
      {event}
    </strong>
  )
}
function Roadblock() {
  const frame = usePane()
  const group = useRef<Group>(null!)
  useFrame(() => {
    group.current.visible = frame().scenario === 'exit_blocked'
  })
  return (
    <group ref={group} position={[68, 0, -3.4]} visible={false}>
      {[-1.55, 1.55].map((zOff) => (
        <group key={zOff} position={[0, 0, zOff]}>
          {[-1.1, 1.1].map((s) => (
            <mesh key={s} position={[0, 0.85, s]} castShadow>
              <boxGeometry args={[0.16, 1.7, 0.16]} />
              <meshStandardMaterial color="#1e293b" roughness={0.7} />
            </mesh>
          ))}
          {[0, 1, 2, 3, 4].map((idx) => (
            <mesh key={idx} position={[0.02, 1.4, -1.2 + idx * 0.6]} castShadow>
              <boxGeometry args={[0.18, 0.48, 0.58]} />
              <meshStandardMaterial
                color={idx % 2 === 0 ? '#f97316' : '#f8fafc'}
                emissive={idx % 2 === 0 ? '#ea580c' : '#cbd5e1'}
                emissiveIntensity={0.28}
                roughness={0.45}
              />
            </mesh>
          ))}
          {[0, 1, 2, 3, 4].map((idx) => (
            <mesh key={'b' + idx} position={[0.02, 0.78, -1.2 + idx * 0.6]} castShadow>
              <boxGeometry args={[0.18, 0.36, 0.58]} />
              <meshStandardMaterial
                color={idx % 2 === 1 ? '#f97316' : '#f8fafc'}
                emissive={idx % 2 === 1 ? '#ea580c' : '#cbd5e1'}
                emissiveIntensity={0.24}
                roughness={0.45}
              />
            </mesh>
          ))}
        </group>
      ))}
      {[-2.3, 0, 2.3].map((zOff) => (
        <group key={'c' + zOff} position={[-1.4, 0, zOff]}>
          <mesh position={[0, 0.08, 0]}>
            <boxGeometry args={[0.7, 0.16, 0.7]} />
            <meshStandardMaterial color="#1e293b" />
          </mesh>
          <mesh position={[0, 0.55, 0]} castShadow>
            <coneGeometry args={[0.28, 0.9, 10]} />
            <meshStandardMaterial color="#f97316" emissive="#ea580c" emissiveIntensity={0.35} roughness={0.4} />
          </mesh>
          <mesh position={[0, 0.52, 0]}>
            <cylinderGeometry args={[0.16, 0.21, 0.16, 10]} />
            <meshStandardMaterial color="#f8fafc" emissive="#e2e8f0" emissiveIntensity={0.25} />
          </mesh>
          <mesh position={[0, 1.05, 0]}>
            <sphereGeometry args={[0.12, 8, 8]} />
            <meshBasicMaterial color="#fbbf24" toneMapped={false} />
          </mesh>
        </group>
      ))}
    </group>
  )
}
export const CorridorScene = memo(function CorridorScene({
  side,
  split,
}: {
  side: 'left' | 'right'
  split: boolean
}) {
  const night = useCorridorStore((s) => s.theme === 'dark')
  const [lost, setLost] = useState(false)
  const anchor = useRef<HTMLElement>(null)
  const cleanupRef = useRef<(() => void) | null>(null)
  useEffect(() => () => {
    cleanupRef.current?.()
    cleanupRef.current = null
  }, [])
  return (
    <section
      className="pane"
      onDoubleClick={() => useCorridorStore.setState((s) => ({ view: 0, recenter: s.recenter + 1 }))}
    >
      <Canvas
        onCreated={({ gl }) => {
          cleanupRef.current?.()
          const canvas = gl.domElement
          const onLost = (event: Event) => {
            event.preventDefault()
            setLost(true)
          }
          const onRestored = () => setLost(false)
          canvas.addEventListener('webglcontextlost', onLost)
          canvas.addEventListener('webglcontextrestored', onRestored)
          cleanupRef.current = () => {
            canvas.removeEventListener('webglcontextlost', onLost)
            canvas.removeEventListener('webglcontextrestored', onRestored)
          }
        }}
        scene={{ environmentIntensity: 0.35 }}
        orthographic
        shadows="percentage"
        dpr={split && window.innerWidth < 768 ? 1 : [1, 1.5]}
        camera={{ position: [54, 166, 131], near: 1, far: 600 }}
        gl={{ antialias: true, toneMapping: ACESFilmicToneMapping }}
      >
        <Pane.Provider value={side}>
          <color attach="background" args={[night ? '#0F172A' : '#EEF2F6']} />
          <Atmosphere split={split} />
          <DaylightLighting />
          <StaticPass>
            <Rain />
            <JunctionSignals />
            <Roadblock />
            <IndianFleet />
            <Pedestrians />
          </StaticPass>
          <ProjectEvent anchor={anchor} />
        </Pane.Provider>
      </Canvas>
      {lost && <button className="glass recover" onClick={() => window.location.reload()}>Graphics interrupted · Retry</button>}
      <EventChip side={side} anchor={anchor} />
    </section>
  )
})
