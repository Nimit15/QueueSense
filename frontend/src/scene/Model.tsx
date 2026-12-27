import { useLayoutEffect, useRef } from 'react'
import { Color, InstancedMesh, Matrix4, Object3D } from 'three'
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js'

export type Shape = 'box' | 'round' | 'ball' | 'wheel' | 'cone' | 'tank'
export type Part = { shape: Shape; matrix: Matrix4; color: Color }
export function model() {
  const parts: Part[] = []
  function add(
    color: string,
    x: number,
    y: number,
    z: number,
    w: number,
    h: number,
    d: number,
    shape: Shape = 'box',
    yaw = 0,
  ) {
    const obj = new Object3D()
    obj.position.set(x, y, z)
    obj.scale.set(w, h, d)
    obj.rotation.y = yaw
    if (shape === 'wheel') obj.rotation.x = Math.PI / 2
    obj.updateMatrix()
    parts.push({ shape, matrix: obj.matrix, color: new Color(color) })
  }
  return { parts, add }
}
export function Geometry({ shape }: { shape: Shape }) {
  if (shape === 'tank') return <cylinderGeometry args={[0.5, 0.5, 1, 20]} />
  if (shape === 'ball') return <icosahedronGeometry args={[0.5, 1]} />
  if (shape === 'wheel') return <cylinderGeometry args={[0.5, 0.5, 1, 14]} />
  if (shape === 'cone') return <coneGeometry args={[0.5, 1, 12]} />
  if (shape === 'round') return <primitive object={rounded} attach="geometry" />
  return <boxGeometry />
}
const rounded = new RoundedBoxGeometry(1, 1, 1, 1, 0.17)
function Batch({ parts, shape, lit }: { parts: Part[]; shape: Shape; lit?: boolean }) {
  const ref = useRef<InstancedMesh>(null!)
  useLayoutEffect(() => {
    const mesh = ref.current
    parts.forEach((p, i) => {
      mesh.setMatrixAt(i, p.matrix)
      mesh.setColorAt(i, p.color)
    })
    mesh.instanceMatrix.needsUpdate = true
    mesh.instanceColor!.needsUpdate = true
    mesh.computeBoundingSphere()
  }, [parts])
  return (
    <instancedMesh ref={ref} args={[undefined, undefined, parts.length]} castShadow receiveShadow>
      <Geometry shape={shape} />
      {lit ? <meshBasicMaterial /> : <meshStandardMaterial roughness={0.84} />}
    </instancedMesh>
  )
}
export function StaticModel({ parts, lit }: { parts: Part[]; lit?: boolean }) {
  return [...new Set(parts.map((p) => p.shape))].map((shape) => (
    <Batch lit={lit} key={shape} shape={shape} parts={parts.filter((p) => p.shape === shape)} />
  ))
}
