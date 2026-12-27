import { CanvasTexture } from 'three'

// Shared falloff for the static lamps and dynamic light pools.
const canvas = document.createElement('canvas')
canvas.width = canvas.height = 96
const ctx = canvas.getContext('2d')!
const gradient = ctx.createRadialGradient(48, 48, 0, 48, 48, 48)
gradient.addColorStop(0, 'white')
gradient.addColorStop(0.42, 'rgba(255,255,255,.46)')
gradient.addColorStop(1, 'rgba(255,255,255,0)')
ctx.fillStyle = gradient
ctx.fillRect(0, 0, 96, 96)
export const glow = new CanvasTexture(canvas)

// A widening, feathered beam projected onto the asphalt.
const beam = document.createElement('canvas')
beam.width = 128
beam.height = 64
const paint = beam.getContext('2d')!
for (let x = 0; x < 128; x++) {
  const t = x / 128
  const radius = 5 + 27 * t
  const edge = paint.createLinearGradient(0, 32 - radius, 0, 32 + radius)
  edge.addColorStop(0, 'transparent')
  edge.addColorStop(0.5, 'white')
  edge.addColorStop(1, 'transparent')
  paint.fillStyle = edge
  paint.globalAlpha = (1 - t) ** 1.35
  paint.fillRect(x, 0, 1, 64)
}
export const headlight = new CanvasTexture(beam)
