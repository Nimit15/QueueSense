import { useFrame } from '@react-three/fiber'
import { useRef } from 'react'
import { MeshStandardMaterial } from 'three'
import { useCorridorStore } from '../store/useCorridorStore'
import { model, StaticModel } from './Model'

import { glow } from './Glow'
const lamps = [-1, 1].flatMap((side) => [
  ...[-84, -64, -24, -9, 9, 24, 64, 84].map((x) => [x, side * 7.6]),
  ...[-42, 42].flatMap((x) => [-1, 1].flatMap((dir) => [22, 39, 56].map((z) => [x + dir * 7.6, side * z]))),
])
function city(night: boolean) {
  const lit = model()
  const { parts, add } = model()
  const chalk = '#f4f4eb',
    amber = '#dbb15f'
  add('#E6ECF2', 0, -0.6, 0, 380, 1, 340)

  for (const x of [-42, 42]) {
    for (let i = -5; i <= 5; i++) {
      const length = (13 - Math.abs(i * 2.25)) * Math.SQRT2
      for (const a of [-1, 1])
        add(amber, x + i * 1.125, 0.013, i * 1.125 * a, length, 0.022, 0.115, 'box', (a * Math.PI) / 4)
    }
    for (const s of [-1, 1]) {
      add(amber, x + 6.5 * s, 0.015, 0, 0.14, 0.022, 13)
      add(amber, x, 0.015, 6.5 * s, 13, 0.022, 0.14)
      for (let i = -6.25; i < 6.5; i += 1.04) {
        add(chalk, x + i, 0.016, s * 8.75, 0.56, 0.03, 2.45)
        add(chalk, x + s * 8.75, 0.016, i, 2.45, 0.03, 0.56)
      }
      add(chalk, x + 3.5 * s, 0.016, -11 * s, 6.7, 0.03, 0.34)
      add(chalk, x - 11 * s, 0.016, -3.5 * s, 0.34, 0.03, 6.7)
      for (const offset of [-6.66, 0, 6.66]) {
        add(chalk, x + offset, 0.012, s * 70, offset ? 0.12 : 0.19, 0.024, 119)
      }
      for (let i = 14; i < 125; i += 5)
        for (const offset of [-3.5, 3.5]) add(chalk, x + offset, 0.012, s * i, 0.15, 0.024, 2.45)
    }
  }
  for (const [x, w] of [
    [0, 63],
    [-100, 95],
    [100, 95],
  ]) {
    for (const offset of [-6.66, 0, 6.66]) add(chalk, x, 0.012, offset, w, 0.024, offset ? 0.12 : 0.19)
    for (let t = 2; t < w - 1; t += 5)
      for (const z of [-3.5, 3.5]) add(chalk, x - w / 2 + t, 0.012, z, 2.45, 0.024, 0.15)
  }
  function tree(x: number, z: number, n: number) {
    const r = 1.52 + (n % 5) * 0.22
    add('#906e56', x, 1.65, z, 0.45, 3, 0.45, 'round')
    const greens = ['#86B89A', '#709e77', '#a4bf86']
    for (let k = 0; k < 4; k++) {
      const angle = n + 2.1 * k
      const spread = k === 3 ? 0 : r * 0.55
      add(
        greens[(n + k) % 3],
        x + spread * Math.cos(angle),
        2 + r + (k === 3 ? r : 0.23 * k),
        z + spread * Math.sin(angle),
        1.5 * r,
        1.9 * r,
        1.45 * r,
        'ball',
      )
    }
  }
  function block(x: number, z: number, w: number, d: number, floors: number) {
    const style = Math.abs((x / 20) * 7 + Math.round(z / 24) * 3 + Math.sign(z) * Math.abs(x / 20) + 31) % 5
    const white = ['#F4F6F9', '#F3EFE7', '#E9DFD3', '#F4F6F9', '#F3EFE7'][style]
    const trim = style === 1 || style === 4 ? '#D9A796' : white
    const glass = ['#8eaab5', '#879a9b', '#93afa7', '#759399', '#a2b3c0'][style]
    add('#becacc', x, 0.52, z, w + 0.7, 0.48, d + 0.7)
    for (let level = 0; level < floors; level++) {
      const y = 0.76 + level * 3.2
      const recess = style === 2 ? Math.floor(level / 2) * 1.45 : 0
      const width = w - recess * 2
      const depth = d - recess * 2
      if (night) {
        for (const side of [-1, 1]) {
          for (let u = 1.5; u < width - 0.8; u += 2.6) {
            const n = Math.abs(Math.round(x * 7 + z * 3 + u * 9 + level * 13 + side))
            if (n % 7 < 3)
              lit.add(
                n % 2 ? '#FDE68A' : '#FCD34D',
                x - width / 2 + u,
                y + 1.29,
                z + side * (depth / 2 - 0.31),
                1.35,
                1.24,
                0.04,
              )
          }
          for (let u = 1.4; u < depth - 1; u += 2.9)
            if (Math.abs(Math.round(z + u * 2 + level * 3 + side)) % 5 < 2)
              lit.add('#FDE68A', x + side * (width / 2 - 0.31), y + 1.3, z - depth / 2 + u, 0.04, 1.2, 1.45)
        }
      }
      add(night ? '#263144' : glass, x, y + 1.1, z, width - 0.64, 2.2, depth - 0.64)
      add(white, x, y + 2.7, z, width, 1, depth)
      if (style === 3) continue
      for (const side of [-1, 1]) {
        const pitch = [3, 4, 5, 3, 1.6][style]
        for (let u = 1; u < width; u += pitch)
          add(
            white,
            x - width / 2 + u,
            y + 1.1,
            z + side * (depth / 2 - 0.2),
            style === 1 ? 1.85 : 0.36,
            2.2,
            0.65,
          )
        if (style === 0 || style === 4)
          add(white, x + side * (width / 2 - 0.55), y + 1.1, z - depth * 0.22, 1.18, 2.22, depth * 0.44)
        if (style === 1 || style === 2) {
          add(trim, x, y + 0.17, z + (side * depth) / 2, width + 0.35, 0.34, 1.7)
          add('#c1ccc5', x, y + 0.61, z + side * (depth / 2 + 0.74), width, 0.6, 0.16)
        }
      }
    }
    const top = 0.76 + floors * 3.2
    const inset = style === 2 ? Math.floor((floors - 1) / 2) * 1.45 : 0
    w -= 2 * inset
    d -= 2 * inset
    add(trim, x, top + 0.2, z, w + 0.35, 0.4, d + 0.35)
    add(night ? (style % 2 ? '#263144' : '#2E3A4E') : '#dae1e2', x, top + 0.42, z, w - 0.65, 0.05, d - 0.65)
    if (style === 3 || style === 0) {
      add(white, x - w * 0.24, top + 1.36, z, w * 0.32, 1.85, d * 0.63)
      for (let k = 0; k < 4; k++)
        for (const side of [-1, 1])
          add('#58778b', x + w * 0.2 + side * 1.55, top + 0.72, z + (k - 1.5) * 1.7, 2.86, 0.21, 1.46)
    } else if (style === 1 || style === 4) {
      for (const side of [-1, 1]) {
        add('#748592', x + w * 0.28, top + 1.5, z + side * 1.42, 2.4, 2.12, 2.4, 'tank')
        for (const a of [-1, 1]) add(trim, x - w * 0.2 + side * 3, top + 1.58, z + a * 3, 0.28, 2.36, 0.28)
      }
      for (let k = -4; k <= 4; k++) add(trim, x - w * 0.2 + k * 0.82, top + 2.8, z, 0.36, 0.25, 7)
    } else add(white, x, top + 1.05, z, w * 0.52, 1.25, d * 0.55)
  }
  // Low planted dividers leave space for the crosswalks.
  for (const [x, width] of [
    [0, 59],
    [-98, 85],
    [98, 85],
  ]) {
    add('#dbd7cd', x, 0.15, 0, width, 0.3, 0.8, 'round')
    for (let i = 1; i < width; i += 1.15)
      add(i % 3 < 1 ? '#87a968' : '#63895c', x - width / 2 + i, 0.41, 0, 1.22, 0.56, 0.64, 'ball')
  }
  for (const x of [-42, 42])
    for (const side of [-1, 1]) {
      add('#dddcd6', x, 0.14, side * 64, 0.65, 0.28, 102)
      add('#85a978', x, 0.34, side * 64, 0.48, 0.22, 101)
    }
  // Glazed shelter, bench, route marker and cantilevered teal canopy.
  add('#a2c1c4', 0, 1.86, -10.7, 11, 3.2, 0.19)
  add('#ba7b4c', 0, 0.94, -9.97, 8, 0.34, 0.89)
  for (const x of [-5, 0, 5]) add('#3f5762', x, 1.97, -10.45, 0.23, 3.49, 0.23)
  add('#227970', 0, 3.81, -9.44, 12.4, 0.43, 3.8, 'round')
  add('#f4f6f9', 0, 4.04, -9.44, 11.8, 0.11, 3.3)
  add('#275d64', 7, 2, -9, 0.15, 3.7, 0.15)
  add('#fab946', 7, 3.6, -9, 1.3, 1.3, 0.25, 'round')
  for (const s of [-1, 1]) {
    for (const [x, w] of [
      [0, 70],
      [-96, 94],
      [96, 94],
    ]) {
      add('#E2E8F0', x, 0.12, s * 76, w, 0.24, 130)
      add('#E2E8F0', x, 0.12, s * 9, w - 8, 0.24, 4)
      for (const side of [-1, 1]) add('#E2E8F0', x + side * (w / 2 - 4), 0.12, s * 11, 8, 0.24, 8, 'tank')
      add('#cfdfd5', x, 0.255, s * 74, w - 7, 0.03, 127)
      for (let t = -w / 2 + 5; t < w / 2 - 3; t += 7.6)
        if (s > 0 || Math.abs(x + t) > 10) tree(x + t, s * (10.5 + Math.sin(t) * 0.75), Math.floor(t + w))
      for (const side of [-1, 1])
        for (let i = 0; i < 12; i++) tree(x + side * (w / 2 - 3), s * (17 + i * 7), i)
    }
    for (let i = -5; i <= 5; i++) {
      if (Math.abs(i) === 2) continue
      const x = i * 20
      for (let j = 0; j < 4; j++) {
        const depth = 14 + ((i + j + 6) % 3) * 2
        const count = 2 + (Math.abs(i * 7 + j * 3 + s) % 5)
        const z = s * (24 + j * 24)
        if ((j === 0 && (i === s || i === -3 || i === 4)) || (j === 1 && i === -s)) {
          add('#a7cba9', x, 0.286, z, 17.6, 0.05, 18, 'round')
          for (const side of [-1, 1]) {
            add('#f6f3e8', x, 0.321, z + side * 5.8, 16, 0.04, 1.4)
            add('#f6f3e8', x + side * 5, 0.322, z, 1.4, 0.04, 14)
            add('#719d7d', x + side * 3, 0.83, z + side * 3.2, 3.8, 1, 1.2, 'round')
          }
          for (let k = -1; k <= 1; k++) tree(x + 5 * k, z + Math.sin(k) * 4, k + 4)
          add('#f5f2e7', x, 0.324, z, 17, 0.04, 1.8)
        } else block(x, z, 15 + ((i + j + 5) % 3), depth, s === 1 && !j ? 2 + (Math.abs(i) % 2) : count)
        add('#eef1ef', x, 0.28, z + 11 * s, 20, 0.04, 2)
        add('#eef1ef', x + 9.6, 0.28, z, 1.4, 0.04, 24)
      }
    }
  }
  for (const [x, z] of lamps) {
    add('#455567', x, 2.55, z, 0.14, 5.1, 0.14)
    add('#455567', x, 5.12, z, 0.85, 0.16, 0.85, 'round')
    lit.add(night ? '#fde68a' : '#fbf8e8', x, 4.9, z, 0.64, 0.32, 0.64, 'round')
  }
  return { parts, lights: lit.parts }
}
const day = city(false),
  dusk = city(true)
export function CityDiorama() {
  const night = useCorridorStore((s) => s.theme === 'dark')
  const { parts, lights } = night ? dusk : day
  const road = useRef<MeshStandardMaterial>(null!)
  useFrame(() => {
    road.current.roughness = useCorridorStore.getState().right.weather === 'rain' ? 0.24 : 0.78
  })
  return (
    <>
      <StaticModel parts={parts} />
      <StaticModel parts={lights} lit />
      {night &&
        lamps.map(([x, z], i) => (
          <group key={i}>
            <mesh position={[x, 0.27, z]} rotation-x={-Math.PI / 2}>
              <planeGeometry args={[12, 12]} />
              <meshBasicMaterial map={glow} transparent depthWrite={false} color="#ffd88a" opacity={0.31} />
            </mesh>
            <sprite position={[x, 5, z]} scale={3.6}>
              <spriteMaterial map={glow} color="#ffe6a0" transparent opacity={0.72} depthWrite={false} />
            </sprite>
          </group>
        ))}
      <mesh position-y={-0.05} receiveShadow>
        <boxGeometry args={[302, 0.1, 302]} />
        <meshStandardMaterial
          emissive={night ? '#1E2532' : '#000000'}
          emissiveIntensity={0.95}
          color={night ? '#1E2532' : '#3F4754'}
          ref={road}
        />
      </mesh>
    </>
  )
}
