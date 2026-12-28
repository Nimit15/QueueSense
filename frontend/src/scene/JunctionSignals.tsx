import { Billboard } from '@react-three/drei/core/Billboard.js'
import { useFrame } from '@react-three/fiber'
import { useRef } from 'react'
import { Color, MeshBasicMaterial, Group, CanvasTexture, Sprite, SRGBColorSpace } from 'three'
import { glow } from './Glow'
import { useCorridorStore, usePane } from '../store/useCorridorStore'

const brackets = new Float32Array(
  [-1, 1].flatMap((x) =>
    [-1, 1].flatMap((z) => [
      x * 5.55,
      0,
      z * 2.09,
      x * 5.55,
      0,
      z * 3.09,
      x * 5.55,
      0,
      z * 3.09,
      x * 4.66,
      0,
      z * 3.09,
      x * 4.27,
      0,
      z * 3.09,
      x * 3.38,
      0,
      z * 3.09,
    ]),
  ),
)
const colors = ['#ff615b', '#ffbd46', '#16ed99']
const amber = new Color('#ffc25a'),
  coral = new Color('#ff6960')

const digits = Array.from({ length: 5 }, (_, i) => {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 96
  const ctx = canvas.getContext('2d')!
  ctx.fillStyle = '#ffce75'
  ctx.beginPath()
  ctx.roundRect(5, 5, 86, 86, 24)
  ctx.fill()
  ctx.fillStyle = '#312111'
  ctx.font = 'bold 70px sans-serif'
  ctx.textAlign = 'center'
  ctx.fillText(String(i + 1), 48, 73)
  const texture = new CanvasTexture(canvas)
  texture.colorSpace = SRGBColorSpace
  return texture
})

const fixedDigitCache = new Map<string, CanvasTexture>()
function getFixedDigitTexture(value: number, phaseColor: 'green' | 'amber' | 'red') {
  const clamped = Math.max(1, Math.min(99, Math.ceil(value)))
  const key = `${clamped}-${phaseColor}`
  let tex = fixedDigitCache.get(key)
  if (tex) return tex
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 96
  const ctx = canvas.getContext('2d')!
  ctx.fillStyle = '#142733'
  ctx.beginPath()
  ctx.roundRect(6, 6, 84, 84, 22)
  ctx.fill()
  ctx.lineWidth = 5
  ctx.strokeStyle = phaseColor === 'green' ? '#16ed99' : phaseColor === 'amber' ? '#ffbd46' : '#ff615b'
  ctx.stroke()
  ctx.fillStyle = phaseColor === 'green' ? '#8cffcf' : phaseColor === 'amber' ? '#ffe09b' : '#ffaaa6'
  ctx.font = 'bold 54px sans-serif'
  ctx.textAlign = 'center'
  ctx.textBaseline = 'middle'
  ctx.fillText(String(clamped), 48, 51)
  tex = new CanvasTexture(canvas)
  tex.colorSpace = SRGBColorSpace
  fixedDigitCache.set(key, tex)
  return tex
}

function Head({ id, index }: { id: string; index: number }) {
  const frame = usePane()
  const night = useCorridorStore((s) => s.theme === 'dark')
  const pool = useRef<MeshBasicMaterial>(null!)
  const dir = ['west', 'south', 'east', 'north'][index]
  const strip = useRef<MeshBasicMaterial>(null!)
  const digit = useRef<Sprite>(null!)
  const halo = useRef<Sprite>(null!)
  const bulbs = useRef<MeshBasicMaterial[]>([])
  useFrame((_) => {
    const f = frame()
    const isSmart = f.mode === 'queuesense_v2'
    const isFixed = f.mode === 'normal_fixed'
    const junction = f.junctions[id]
    const phase = junction?.phase
    const active =
      isSmart && phase === 'FLASHING_AMBER'
        ? (f.time_s % 1 < 0.5 ? 1 : -1)
        : !phase || phase === 'FLASHING_AMBER'
          ? -1
          : phase.startsWith(index % 2 ? 'NS' : 'EW') && !phase.endsWith('RED')
            ? phase.endsWith('GREEN')
              ? 2
              : 1
            : 0
    if (isSmart) {
      const remaining = junction?.amber_countdown_s?.[dir]
      digit.current.visible = !!remaining
      if (remaining) {
        digit.current.material.map = digits[Math.max(0, Math.min(digits.length - 1, Math.ceil(remaining) - 1))]
      }
    } else if (
      isFixed &&
      (index === 0 || index === 1) &&
      junction?.fixed_countdown_s != null &&
      junction.fixed_countdown_s > 0 &&
      active >= 0
    ) {
      const phaseColor = active === 2 ? 'green' : active === 1 ? 'amber' : 'red'
      digit.current.visible = true
      digit.current.material.map = getFixedDigitTexture(junction.fixed_countdown_s, phaseColor)
    } else {
      digit.current.visible = false
    }
    halo.current.visible = active === 1
    bulbs.current.forEach((m, i) => m.color.set(i === active ? colors[i] : '#414c54'))
    pool.current.visible = night && active >= 0
    if (active >= 0) pool.current.color.set(colors[active])
    const n = isSmart ? junction?.exit_box_occupancy[dir] : null
    strip.current.visible = isSmart && n != null && n >= 0.6
    if (strip.current.visible && n != null) {
      strip.current.color.copy(n >= 0.75 ? coral : amber)
      strip.current.opacity = n >= 0.75 ? 0.84 : 0.32
    }
  })
  return (
    <group rotation-y={(index * Math.PI) / 2}>
      <mesh position={[-11.6, 4, -7.62]} castShadow>
        <cylinderGeometry args={[0.18, 0.29, 8, 10]} />
        <meshStandardMaterial color="#364852" />
      </mesh>
      <mesh position={[-11.6, 7.72, -4.8]} castShadow>
        <boxGeometry args={[0.38, 0.42, 6.15]} />
        <meshStandardMaterial color="#364852" />
      </mesh>
      <mesh position={[-11.6, 8.15, -7.62]}>
        <cylinderGeometry args={[0.52, 0.57, 0.68, 12]} />
        <meshStandardMaterial color="#f3efe7" />
      </mesh>
      <mesh position={[-11.6, 7.83, -7.62]}>
        <sphereGeometry args={[0.48, 12, 8]} />
        <meshStandardMaterial color="#142733" />
      </mesh>
      <mesh position={[-10, 0.09, -3.4]} rotation-x={-Math.PI / 2}>
        <planeGeometry args={[7, 7]} />
        <meshBasicMaterial
          ref={pool}
          map={glow}
          transparent
          opacity={0.4}
          depthWrite={false}
          toneMapped={false}
        />
      </mesh>
      <Billboard position={[-11.6, 6.45, -3.4]}>
        <sprite ref={digit} position={[0, 4.1, 0.7]} scale={3.6}>
          <spriteMaterial map={digits[0]} toneMapped={false} depthWrite={false} />
        </sprite>
        <sprite ref={halo} position={[0, 0, 1.1]} scale={4.8}>
          <spriteMaterial map={glow} color="#ffab35" opacity={0.65} toneMapped={false} depthWrite={false} />
        </sprite>
        <mesh castShadow>
          <boxGeometry args={[1.9, 4.82, 0.78]} />
          <meshStandardMaterial color="#162935" />
        </mesh>
        {colors.map((c, i) => (
          <mesh key={c} position={[0, 1.5 - i * 1.5, 0.41]}>
            <sphereGeometry args={[0.66, 12, 10]} />
            <meshBasicMaterial
              ref={(m) => {
                if (m) bulbs.current[i] = m
              }}
              fog={false}
              toneMapped={false}
            />
          </mesh>
        ))}
      </Billboard>
      <lineSegments position={[16.7, 0.089, -3.56]}>
        <bufferGeometry>
          <bufferAttribute attach="attributes-position" args={[brackets, 3]} />
        </bufferGeometry>
        <lineBasicMaterial color="#dde7ed" transparent opacity={0.56} />
      </lineSegments>
      <mesh position={[16.7, 0.062, -3.56]}>
        <boxGeometry args={[11.1, 0.035, 6.18]} />
        <meshBasicMaterial ref={strip} transparent opacity={0.52} depthWrite={false} toneMapped={false} />
      </mesh>
    </group>
  )
}
export function JunctionSignals() {
  const frame = usePane()
  const wave = useRef<Group>(null!),
    pulse = useRef<MeshBasicMaterial>(null!)
  useFrame(() => {
    const { kpis, time_s, mode } = frame()
    wave.current.visible =
      mode === 'queuesense_v2' &&
      (kpis?.emergency_stage === 'CORRIDOR_CLEAR' || kpis?.emergency_stage === 'FLUSHING_J2')
    pulse.current.opacity = 0.44 + 0.09 * Math.sin(time_s * 4)
    wave.current.children[1].position.x = (time_s * 8) % 7
  })
  return (
    <>
      {[-42, 42].map((x, i) => (
        <group key={x} position-x={x}>
          {[0, 1, 2, 3].map((index) => (
            <Head key={index} index={index} id={'J' + (i + 1)} />
          ))}
        </group>
      ))}
      <group ref={wave}>
        <mesh position={[0, 0.065, -1.75]}>
          <boxGeometry args={[84, 0.025, 3.35]} />
          <meshBasicMaterial ref={pulse} color="#00e992" transparent depthWrite={false} toneMapped={false} />
        </mesh>
        <group>
          {Array.from({ length: 11 }, (_, i) =>
            [-1, 1].map((s) => (
              <mesh key={i * 2 + s / 2} position={[i * 7 - 38, 0.09, -1.75 + s * 0.53]} rotation-y={s * 0.8}>
                <boxGeometry args={[1.85, 0.03, 0.46]} />
                <meshBasicMaterial color="#61ffc4" toneMapped={false} />
              </mesh>
            )),
          )}
        </group>
      </group>
    </>
  )
}
