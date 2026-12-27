// Fiber 9 expects a mutable elapsedTime and a clock that advances on getDelta.
export * from '../node_modules/three/build/three.module.js'
import { Timer } from '../node_modules/three/build/three.module.js'
export class Clock {
  timer = new Timer()
  elapsedTime = 0
  running = true
  start() {
    this.timer.reset()
    this.elapsedTime = 0
    this.running = true
  }
  stop() {
    this.running = false
  }
  getDelta() {
    if (!this.running) return 0
    this.timer.update()
    const delta = this.timer.getDelta()
    this.elapsedTime += delta
    return delta
  }
  getElapsedTime() {
    this.getDelta()
    return this.elapsedTime
  }
}
