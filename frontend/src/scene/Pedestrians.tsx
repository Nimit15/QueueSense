import { useFrame } from '@react-three/fiber'
import { useRef } from 'react'
import { Color, InstancedMesh, Object3D } from 'three'
import { usePane } from '../store/useCorridorStore'

const colors = ['#fa9159', '#6bc4e7', '#ffcd50', '#46ba95', '#33475a', '#985d43'].map((c) => new Color(c))
const part = new Object3D()
export function Pedestrians() {
  const frame = usePane()
  const people = useRef<InstancedMesh>(null!)
  useFrame(() => {
    const mesh = people.current
    mesh.count = 0
    function add(x: number, y: number, z: number, w: number, h: number, color: number) {
      part.position.set(x, y, z)
      part.scale.set(w, h, w)
      part.updateMatrix()
      mesh.setMatrixAt(mesh.count, part.matrix)
      mesh.setColorAt(mesh.count++, colors[color])
    }
    const f = frame()
    for (const [id, j] of Object.entries(f.junctions)) {
      const center = id === 'J1' ? -42 : 42
      for (const [arm, walk] of Object.entries(j.crosswalks)) {
        const along = arm === 'north' || arm === 'south'
        const side = arm === 'north' || arm === 'west' ? -1 : 1
        for (const direction of [-1, 1]) {
          const progress = Number.isFinite(walk.progress) ? Math.max(0, Math.min(1, walk.progress)) : 0
          const at = direction * (walk.crossing ? 7.9 - 15.8 * progress : 7.9)
          const stripe = side * 8.75 + direction * 0.55
          const x = center + (along ? at : stripe),
            z = along ? stripe : at
          const step = walk.crossing ? Math.sin(progress * Math.PI * 24) : 0
          const y = Math.abs(step) * 0.09 + (Math.abs(at) > 7.2 ? 0.22 : 0.04)
          for (const leg of [-1, 1]) {
            add(
              x + leg * (along ? step * 0.23 : 0.15),
              y + 0.4,
              z + leg * (along ? 0.15 : step * 0.23),
              0.21,
              0.86,
              4,
            )
          }
          add(x, y + 1.1, z, 0.68, 1.04, (along ? 0 : 2) + (direction > 0 ? 1 : 0))
          add(x, y + 1.8, z, 0.51, 0.55, 5)
          add(x, y + 1.96, z, 0.52, 0.32, 4)
        }
      }
    }
    mesh.instanceMatrix.needsUpdate = true
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true
  })
  return (
    <instancedMesh ref={people} args={[undefined, undefined, 80]} frustumCulled={false}>
      <sphereGeometry args={[0.5, 10, 8]} />
      <meshStandardMaterial roughness={0.85} />
    </instancedMesh>
  )
}
