import { useCorridorStore } from '../store/useCorridorStore'
import { sky } from './StudioSky'
export function DaylightLighting() {
  const night = useCorridorStore((s) => s.theme === 'dark')
  return (
    <>
      {!night && <primitive object={sky} attach="environment" />}
      <hemisphereLight args={night ? ['#9ab7ed', '#657695', 0.68] : ['#DCE8F7', '#CBD5E1', 1.4]} />
      <directionalLight
        position={[-55, 95, 45]}
        color={night ? '#b6ceff' : '#fff7ea'}
        intensity={night ? 0.82 : 2.5}
        castShadow
        shadow-mapSize={[2048, 2048]}
        shadow-camera-left={-105}
        shadow-camera-right={105}
        shadow-camera-top={96}
        shadow-camera-bottom={-96}
        shadow-camera-far={265}
        shadow-bias={-0.00014}
        shadow-normalBias={0.055}
        shadow-radius={2.2}
      />
    </>
  )
}
