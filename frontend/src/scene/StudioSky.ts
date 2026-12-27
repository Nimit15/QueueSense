import { CubeUVReflectionMapping, DataTexture, LinearFilter } from 'three'

// Analytic studio bounce in Three's CubeUV layout. Each roughness level
// widens the overhead softbox and the warm fill on the negative Z face.
function studioSky() {
  const width = 3 * 7 * 16
  const pixels = new Uint8Array(width * 128 * 4)
  for (let mip = 5; mip >= -2; mip--) {
    const n = mip === 5 ? 32 : 16
    const blur = (5 - mip) / 7
    for (let face = 0; face < 6; face++)
      for (let y = 0; y < n; y++)
        for (let x = 0; x < n; x++) {
          const u = (2 * x + 1 - n) / (n - 2),
            v = (2 * y + 1 - n) / (n - 2)
          const panel = Math.max(0, 1 - (u * u + v * v) / (1 + blur))
          const light = (face === 1 ? 1 : face === 5 ? 0.75 : 0) * panel * (1 - blur) + 0.25 * blur
          const col = (face % 3) * n + x + Math.max(0, 4 - mip) * 48
          const row = 4 * (32 - n) + (face >= 3 ? n : 0) + y
          const i = 4 * (row * width + col)
          pixels[i] = light * (face === 1 ? 220 : 255)
          pixels[i + 1] = light * 239
          pixels[i + 2] = light * (face === 1 ? 255 : 210)
          pixels[i + 3] = 255
        }
  }
  const map = new DataTexture(pixels, width, 128)
  map.mapping = CubeUVReflectionMapping
  map.minFilter = map.magFilter = LinearFilter
  map.needsUpdate = true
  return map
}
export const sky = studioSky()
