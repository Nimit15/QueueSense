import { useFrame } from '@react-three/fiber'
import { useRef } from 'react'
import { Color, InstancedMesh, Matrix4, Mesh, MeshBasicMaterial, Object3D } from 'three'
import { glow, headlight } from './Glow'
import { useCorridorStore, usePane, type Vehicle } from '../store/useCorridorStore'
import { Geometry, model, type Shape, type Part } from './Model'

const shades = ['#fffaf0', '#8db8a3', '#d57956', '#7291ac']
function build(v: Vehicle) {
  const { parts, add } = model()
  const { length: l, width: w, kind: k } = v
  const bike = k === 'two_wheeler',
    auto = k === 'auto',
    bus = k === 'bus'
  const glass = '#304457',
    white = '#fffefa',
    red = '#ed544e',
    paint = shades[(v.id + Math.floor(v.id / 4)) % 4]
  const r = bus ? 0.51 : bike ? 0.32 : auto ? 0.26 : 0.34
  for (const s of [-1, 1]) {
    const axle = l * 0.33 * s
    for (const side of bike || (auto && s === 1) ? [0] : [-1, 1]) {
      const z = side * (w / 2 - 0.14)
      add('#242f39', axle, r, z, r * 2, r * 2, 0.25, 'wheel')
      add('#bfcad1', axle, r, z, r, r, 0.27, 'wheel')
    }
  }
  add('#303940', 0, 0.072, 0, l * 0.98, 0.035, w, 'round')
  if (bike) {
    add(paint, 0.06, 0.58, 0, 1.55, 0.48, 0.53, 'round')
    add(glass, -0.23, 0.87, 0, 0.73, 0.18, 0.52, 'round')
    add(['#ed8369', '#75bde2', '#f4c780'][v.id % 3], -0.09, 1.23, 0, 0.51, 0.8, 0.65, 'round')
    add(glass, 0.05, 1.85, 0, 0.53, 0.53, 0.53, 'ball')
    add(glass, 0.53, 1.15, 0, 0.13, 0.13, 0.78)
    for (const s of [-1, 1]) add('#465768', 0.01, 0.81, s * 0.3, 0.61, 0.49, 0.18, 'round')
  } else if (auto) {
    add('#F4C430', 0, 0.72, 0, l, 0.87, w, 'round')
    add(glass, -0.05, 1.34, 0, l * 0.9, 0.83, w * 0.91, 'round')
    add('#2E7D5B', -0.23, 1.78, 0, l * 0.87, 0.46, w, 'round')
    add('#2E7D5B', -1.15, 1.36, 0, 0.38, 1, w, 'round')
    add('#F4C430', 0.42, 1.32, 0, 0.12, 0.86, w * 0.95)
  } else if (k === 'car') {
    add(paint, 0, 0.73, 0, l, 0.94, w, 'round')
    add(glass, -0.18, 1.23, 0, 3.04, 0.79, 1.66, 'round')
    add(paint, -0.27, 1.61, 0, 2.23, 0.2, 1.56, 'round')
    add(paint, -0.42, 1.32, 0, 0.15, 0.55, 1.69)
  } else if (bus) {
    const enamel = v.id % 2 ? '#239f9c' : '#e36c50'
    add(enamel, 0, 1.04, 0, l, 1.35, w, 'round')
    add(glass, 0, 2.17, 0, l - 0.09, 1.24, w - 0.1)
    for (let t = -5; t <= 5; t += 1.45) add(enamel, t, 2.18, 0, 0.12, 1.24, w)
    add(enamel, 0, 2.96, 0, l, 0.49, w, 'round')
    add(white, 0, 3.23, 0, 9.9, 0.15, 2.22, 'round')
    add('#bacdd1', -1, 3.42, 0, 3.8, 0.34, 1.44, 'round')
  } else {
    add(white, 0, 0.88, 0, l, 1.16, w, 'round')
    add(glass, 1.45, 1.64, 0, 1.55, 1.25, w - 0.12, 'round')
    add(white, -0.65, 1.84, 0, 3.66, 1.7, w, 'round')
    add(red, -0.06, 1.24, 0, l - 0.12, 0.32, w + 0.02)
    add(red, -0.62, 2.7, 0, 1.36, 0.05, 0.36)
    add(red, -0.62, 2.7, 0, 0.36, 0.05, 1.36)
  }
  if (!bike)
    for (const s of [-1, 1]) {
      add(red, -l * 0.49, 0.84, s * w * 0.3, 0.14, 0.24, 0.28)
      add(white, l * 0.49, 0.8, s * w * 0.3, 0.14, 0.2, 0.28)
    }
  return parts
}
const shapes: Shape[] = ['box', 'round', 'ball', 'wheel']
const cache = new Map<string, Part[]>()
const coral = new Color('#ff655e'),
  sky = new Color('#54beff'),
  pulse = new Color()
const brake = new Color('#ff2923'),
  amber = new Color('#ffb311'),
  cue = new Object3D()
const matrix = new Matrix4(),
  root = new Object3D()
export function IndianFleet() {
  const night = useCorridorStore((s) => s.theme === 'dark')
  const frame = usePane()
  const meshes = useRef({} as Record<Shape, InstancedMesh>)
  const lamps = useRef<InstancedMesh>(null!),
    beams = useRef<InstancedMesh>(null!)
  const buffer = useRef({
    time: -1,
    received: 0,
    scene: '',
    previous: new Map<number, Vehicle>(),
    current: new Map<number, Vehicle>(),
    interval: 50,
  })
  const hazard = useRef<Object3D>(null!),
    beacon = useRef<Mesh>(null!),
    ring = useRef<MeshBasicMaterial>(null!)
  useFrame((_, delta) => {
    const { vehicles, time_s: t, scenario, mode, seed, weather, paused } = frame()
    const b = buffer.current,
      scene = frame().run_id ?? scenario + mode + seed + weather
    const now = performance.now()
    if (t !== b.time || scene !== b.scene) {
      const interval = (t - b.time) * 1000
      b.previous = scene === b.scene && interval > 0 && interval < 200 ? b.current : new Map()
      b.current = new Map(vehicles.map((v) => [v.id, v]))
      b.scene = scene
      b.interval = Math.max(1, interval)
      b.received = now
      b.time = t
    }
    // Play a full tick over its measured duration. At 20 Hz this trails by one tick.
    const blend = paused ? 1 : Math.max(0, Math.min(1, (now - b.received) / b.interval))
    const light = lamps.current,
      cone = beams.current
    light.count = cone.count = 0
    hazard.current.visible = beacon.current.visible = false
    for (const shape of shapes) meshes.current[shape].count = 0
    for (const v of vehicles) {
      if (!Number.isFinite(v.x) || !Number.isFinite(v.z) || !Number.isFinite(v.heading)) continue
      const prev = b.previous.get(v.id)
      const old =
        prev && Number.isFinite(prev.x) && Number.isFinite(prev.z) && Number.isFinite(prev.heading)
          ? prev
          : v
      const distSq = (v.x - old.x) ** 2 + (v.z - old.z) ** 2
      const safeBlend = distSq > 36 ? 1 : blend
      const yaw = v.heading - old.heading
      root.position.set(old.x + (v.x - old.x) * safeBlend, 0, old.z + (v.z - old.z) * safeBlend)
      const rawA = Number.isFinite(v.acceleration) ? v.acceleration : 0
      const oldA = Number.isFinite(old.acceleration) ? old.acceleration : rawA
      const a = oldA + (rawA - oldA) * safeBlend
      root.rotation.set(
        0,
        old.heading + Math.atan2(Math.sin(yaw), Math.cos(yaw)) * safeBlend,
        Math.max(-0.022, Math.min(0.016, a * 0.004)),
      )
      root.updateMatrix()
      for (const sign of [-1, 1]) {
        if (v.kind === 'ambulance') {
          cue.position.set(1.46, 2.54, sign * 0.45)
          cue.rotation.set(0, 0, 0)
          cue.scale.set(0.48, 0.44, 0.74)
          cue.updateMatrix()
          light.setMatrixAt(light.count, matrix.multiplyMatrices(root.matrix, cue.matrix))
          light.setColorAt(
            light.count++,
            pulse.copy(sign < 0 ? coral : sky).multiplyScalar(0.68 + 0.32 * sign * Math.sin(t * 10)),
          )
        }
        const back = v.speed < 0.2 || a < -0.35
        const flash = v.stalled || v.blinker === (sign === 1 ? 'right' : 'left')
        if (night || back || flash) {
          const turn = flash && Math.sin(t * 8 + v.id) > 0.05
          if (night || turn || back) {
            cue.position.set(-v.length * 0.51, v.kind === 'two_wheeler' ? 0.76 : 1, sign * v.width * 0.34)
            cue.rotation.set(0, 0, 0)
            const radius = turn ? 0.6 : back ? 0.44 : 0.29
            cue.scale.set(0.28, radius, radius)
            cue.updateMatrix()
            light.setMatrixAt(light.count, matrix.multiplyMatrices(root.matrix, cue.matrix))
            light.setColorAt(light.count++, turn ? amber : brake)
          }
        }
        if (night || weather === 'dense_fog' || weather === 'rain') {
          cue.position.set(v.length / 2 + 2.65, 0.11, sign * v.width * 0.32)
          cue.scale.set(5.6, 3.4, 1)
          cue.rotation.set(-Math.PI / 2, 0, 0)
          cue.updateMatrix()
          cone.setMatrixAt(cone.count++, matrix.multiplyMatrices(root.matrix, cue.matrix))
        }
      }
      const key = v.kind + (v.id % 48)
      if (!cache.has(key)) cache.set(key, build(v))
      for (const p of cache.get(key)!) {
        const mesh = meshes.current[p.shape]
        const index = mesh.count++
        mesh.setMatrixAt(index, matrix.multiplyMatrices(root.matrix, p.matrix))
        mesh.setColorAt(index, p.color)
      }
      if (v.stalled) {
        hazard.current.visible = true
        hazard.current.position.copy(root.position)
        ring.current.opacity = 0.64 + 0.28 * Math.sin(t * 5)
      }
      if (v.kind === 'ambulance') {
        beacon.current.visible = true
        beacon.current.position.set(root.position.x + 1.46, 2.45, root.position.z)
        ;(beacon.current.material as MeshBasicMaterial).opacity = 0.32 + 0.18 * Math.cos(t * 10)
      }
    }
    light.instanceMatrix.needsUpdate = cone.instanceMatrix.needsUpdate = true
    if (light.instanceColor) light.instanceColor.needsUpdate = true
    const material = cone.material as MeshBasicMaterial
    const safeDelta = Math.min(0.2, Math.max(0, delta))
    material.opacity +=
      ((night ? 0.86 : weather === 'dense_fog' ? 0.34 : 0.22) - material.opacity) * (1 - Math.exp(-6 * safeDelta))
    for (const shape of shapes) {
      const m = meshes.current[shape]
      m.instanceMatrix.needsUpdate = true
      if (m.instanceColor) m.instanceColor.needsUpdate = true
    }
  })
  return (
    <>
      {shapes.map((shape) => (
        <instancedMesh
          key={shape}
          ref={(m) => {
            if (m) meshes.current[shape] = m
          }}
          args={[undefined, undefined, 4096]}
          castShadow
          receiveShadow
          frustumCulled={false}
        >
          <Geometry shape={shape} />
          <meshStandardMaterial roughness={0.55} />
        </instancedMesh>
      ))}
      <instancedMesh ref={lamps} args={[undefined, undefined, 1024]} frustumCulled={false}>
        <sphereGeometry args={[0.64, 8, 6]} />
        <meshBasicMaterial fog={false} toneMapped={false} />
      </instancedMesh>
      <instancedMesh ref={beams} args={[undefined, undefined, 1024]} frustumCulled={false}>
        <planeGeometry />
        <meshBasicMaterial
          transparent
          map={headlight}
          opacity={0.22}
          depthWrite={false}
          color="#ffebaf"
          fog={false}
          toneMapped={false}
        />
      </instancedMesh>
      <group ref={hazard}>
        <mesh position-y={0.08} rotation-x={-Math.PI / 2} scale={[7.22, 2.45, 1]}>
          <ringGeometry args={[0.86, 1, 64]} />
          <meshBasicMaterial ref={ring} color="#ffb129" transparent toneMapped={false} />
        </mesh>
        {[-1, 1].map((s) => (
          <mesh key={s} position={[-6, 0.64, s * 1.12]} castShadow>
            <coneGeometry args={[0.34, 1.28, 10]} />
            <meshStandardMaterial color="#ff791b" />
          </mesh>
        ))}
      </group>
      <mesh ref={beacon}>
        {night && (
          <sprite scale={6}>
            <spriteMaterial map={glow} color="#ff4141" transparent opacity={0.72} depthWrite={false} />
          </sprite>
        )}
        <boxGeometry args={[0.52, 0.4, 1.74]} />
        <meshBasicMaterial color="#bcd5ea" transparent toneMapped={false} />
      </mesh>
    </>
  )
}
