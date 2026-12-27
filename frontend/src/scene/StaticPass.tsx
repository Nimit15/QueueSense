import { useFrame, useThree } from '@react-three/fiber'
import { useEffect, useMemo, useRef, type ReactNode } from 'react'
import { DepthTexture, Fog, Group, Matrix4, WebGLRenderTarget, HalfFloatType, Vector2 } from 'three'
import { CityDiorama } from './CityDiorama'

// Preserve depth as well as colour so vehicles still disappear behind
// buildings. Repaint the city only for a camera, viewport or weather change.
export function StaticPass({ children }: { children: ReactNode }) {
  const city = useRef<Group>(null!),
    traffic = useRef<Group>(null!),
    backdrop = useRef<Group>(null!)
  const cache = useMemo(() => {
    const target = new WebGLRenderTarget(1, 1, {
      type: HalfFloatType,
      samples: 4,
      depthTexture: new DepthTexture(1, 1),
    })
    return {
      target,
      size: new Vector2(),
      vp: new Matrix4(),
      previous: new Matrix4(),
      fog: '',
      uniforms: { paint: { value: target.texture }, depth: { value: target.depthTexture } },
    }
  }, [])
  const canvas = useThree((s) => s.gl.domElement)
  useEffect(() => {
    // Three rebuilds its GPU resources in place. Repaint the lost city texture.
    const release = () => cache.target.dispose()
    const invalidate = () => { cache.fog = '' }
    canvas.addEventListener('webglcontextlost', release)
    canvas.addEventListener('webglcontextrestored', invalidate)
    return () => {
      canvas.removeEventListener('webglcontextlost', release)
      canvas.removeEventListener('webglcontextrestored', invalidate)
      cache.target.dispose()
    }
  }, [canvas, cache])
  useFrame(({ gl, scene, camera }) => {
    if (gl.getContext().isContextLost()) return
    const { target, size, vp, previous } = cache
    gl.getDrawingBufferSize(size)
    camera.updateMatrixWorld()
    vp.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse)
    const fog = scene.fog as Fog
    const key = fog.color.getHexString() + Math.round(fog.near) + '/' + Math.round(fog.far)
    if (!vp.equals(previous) || size.x !== target.width || size.y !== target.height || key !== cache.fog) {
      target.setSize(size.x, size.y)
      previous.copy(vp)
      cache.fog = key
      gl.shadowMap.autoUpdate = false
      gl.shadowMap.needsUpdate = true
      city.current.visible = true
      backdrop.current.visible = traffic.current.visible = false
      gl.setRenderTarget(target)
      gl.render(scene, camera)
      gl.setRenderTarget(null)
      city.current.visible = false
      backdrop.current.visible = traffic.current.visible = true
    }
    gl.render(scene, camera)
  }, 1)
  return (
    <>
      <group ref={city}>
        <CityDiorama />
      </group>
      <group ref={traffic}>{children}</group>
      <group ref={backdrop}>
        <mesh frustumCulled={false} renderOrder={-100}>
          <planeGeometry args={[2, 2]} />
          <shaderMaterial
            uniforms={cache.uniforms}
            vertexShader="varying vec2 coord; void main(){coord=uv;gl_Position=vec4(position.xy,0.,1.);}"
            fragmentShader={`uniform sampler2D paint,depth;
 varying vec2 coord;
 void main(){
 gl_FragDepth=texture2D(depth,coord).x;
 gl_FragColor=texture2D(paint,coord);
 #include <tonemapping_fragment>
 #include <colorspace_fragment>
 }`}
          />
        </mesh>
      </group>
    </>
  )
}
