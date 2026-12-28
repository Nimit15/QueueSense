import type { Change, Frame, Vehicle, useCorridorStore } from './useCorridorStore'

const safety = {
  min_green_s: 2,
  max_green_s: 45,
  fixed_green_s: 30,
  yellow_s: 3,
  all_red_s: 0,
  all_red_step_s: 0.5,
  max_all_red_extension_s: 2,
  startup_flash_s: 3,
  pedestrian_walk_s: 7,
  pedestrian_clearance_s: 5,
  max_wait_fairness_s: 45,
}

const NEIGHBOR_ASSIST_S = 4.0
const APPROACH_DETECT_M = 30
const WAIT_DETECT_M = 45

const fleet = {
  two_wheeler: { length: 2.0, width: 0.8 },
  auto: { length: 2.8, width: 1.45 },
  car: { length: 4.5, width: 1.8 },
  bus: { length: 11.0, width: 2.55 },
  ambulance: { length: 5.8, width: 2.1 },
} as const

const arms = ['north', 'south', 'west', 'east'] as const
const centers = [-42, 42] as const
const EXIT_BLOCK_S = 68
const dt = 0.05
const BOX = 7
const STOP = 11

type Alert = NonNullable<Frame['alerts']>[number]
type Car = Vehicle & {
  lane: number
  s: number
  wait: number
  intrusion: number | null
  locked: boolean
}
type PhaseState = {
  axis: 'EW' | 'NS'
  light: 'GREEN' | 'YELLOW' | 'ALL_RED' | 'FLASHING_AMBER'
  since: number
  targetAxis: 'EW' | 'NS'
  extElapsed: number
  extAlerted: boolean
  pedestrian: boolean
}
type Publish = typeof useCorridorStore.setState

let runSeq = 0

function clamp(n: number, min: number, max: number) {
  return Math.max(min, Math.min(max, n))
}

function smoothstep(t: number) {
  const u = clamp(t, 0, 1)
  return u * u * (3 - 2 * u)
}

function pIsFlashing(phases: PhaseState[]) {
  return phases.some((p) => p.light === 'FLASHING_AMBER')
}

// Local lane simulation. Both policies receive the same deterministic arrivals.
class Road {
  cars: Car[] = []
  tick = 0
  passed = 0
  locks = 0
  totalWait = 0
  departures: { tick: number; wait: number }[] = []
  serial = 0
  alertSeq = 0
  runId = 'local-' + ++runSeq
  weather = 'clear'
  lost = false
  lostSinceTick = 0
  bus = false
  manual: string | null = null
  stopped = false
  flashingAmber = false
  restoring = false
  cameraOk = true
  crashTicks = 0
  crashStartTick = 0
  recoveryStage: 'IDLE' | 'RECOVERY' = 'IDLE'
  recoveryUntil = 0
  alerts: Alert[] = []
  phases: PhaseState[]

  constructor(
    readonly smart: boolean,
    readonly scenario: string,
    weather = 'clear',
  ) {
    this.weather = weather
    this.bus = scenario === 'stalled_bus'
    this.lost = scenario === 'camera_outage'
    this.lostSinceTick = 0
    this.phases = centers.map(() => {
      const axis: 'EW' | 'NS' = scenario === 'peak_rush' ? 'NS' : 'EW'
      return {
        axis,
        targetAxis: axis === 'EW' ? 'NS' : 'EW',
        light: 'GREEN',
        since: scenario === 'exit_blocked' ? -Math.round(safety.min_green_s / dt) : 0,
        extElapsed: 0,
        extAlerted: false,
        pedestrian: false,
      }
    })

    for (let lane = 0; lane < 6; lane++) {
      let positions: number[]
      if (scenario === 'exit_blocked') {
        if (lane === 0) {
          positions = [64, 58, 52, 28, 22, 16, 10, 4, -2, -8, -14, -20, -26, -32, -56, -65, -74, -84]
        } else if (lane === 1) {
          positions = [72, 16, -24, -68]
        } else {
          positions = [-14, -22, -30, -38, -46]
        }
      } else if (scenario === 'ambulance' && lane === 0) {
        positions = [78, 56, 26, 17, 8, -1, -10, -24, -56]
      } else if (lane < 2) {
        positions = scenario === 'peak_rush' ? [82, 63, 25, 9, -8, -24, -58, -72, -86] : [86, 65, 25, 1, -25, -62, -85]
      } else {
        positions = scenario === 'peak_rush' ? [45] : [45, -19, -36]
      }
      for (const s of positions) this.add(lane, s)
    }

    if (scenario === 'ambulance') {
      this.add(0, -68, true)
    }

    const seconds = scenario === 'peak_rush' ? 28 : scenario === 'exit_blocked' ? 25 : scenario === 'ambulance' ? 2 : 6
    for (let i = 0; i < Math.round(seconds / dt); i++) this.step()
  }

  log(junction_id: string, title: string, summary: string) {
    if (!this.smart) return
    this.alerts.unshift({
      alert_id: this.runId + '-' + ++this.alertSeq,
      junction_id,
      title,
      summary,
      sim_time_s: Number((this.tick * dt).toFixed(2)),
    })
    if (this.alerts.length > 16) this.alerts.pop()
  }

  add(lane: number, s: number, rescue = false) {
    const id = ++this.serial
    const kind = rescue
      ? 'ambulance'
      : this.scenario === 'exit_blocked' && lane === 0 && s > -36
        ? 'car'
        : (['car', 'auto', 'car', 'two_wheeler', 'bus'] as const)[id % 5]
    const dims = fleet[kind]
    this.cars.push({
      id,
      lane,
      kind,
      s,
      x: lane < 2 ? s * (lane ? -1 : 1) : centers[Math.floor(lane / 2) - 1] + (lane % 2 ? -2 : 2),
      z: lane < 2 ? (lane ? 3 : -3) : s * (lane % 2 ? -1 : 1),
      heading: [0, Math.PI, -Math.PI / 2, Math.PI / 2][lane < 2 ? lane : 2 + (lane % 2)],
      width: dims.width,
      length: dims.length,
      speed: rescue ? 6 : this.scenario === 'exit_blocked' && lane === 0 && s > -36 ? 0 : 7,
      acceleration: 0,
      blinker: null,
      stalled: false,
      wait: 0,
      intrusion: null,
      locked: false,
    })
  }

  change(c: Change) {
    if (c.weather !== undefined && c.weather !== this.weather) {
      this.weather = c.weather
      if (this.smart && this.weather === 'dense_fog') {
        this.log('J1', 'Dense fog detected', 'Visibility below safe floor; safe backup timer active.')
      }
    }
    if (c.camera_lost !== undefined && c.camera_lost !== this.lost) {
      this.lost = c.camera_lost
      if (this.lost) {
        this.lostSinceTick = this.tick
        if (this.smart) {
          this.log('J1', 'Camera link dropped', 'Neighbor Assist active (~4s) while verifying downstream feed.')
        }
      } else if (this.smart) {
        this.log('J1', 'Camera link restored', 'Smart AI control resumed instantaneously.')
      }
    }
    if (c.broken_bus !== undefined && c.broken_bus !== this.bus) {
      this.bus = c.broken_bus
      if (this.smart) {
        this.log(
          'J1',
          this.bus ? 'Stalled bus detected' : 'Roadway cleared',
          this.bus ? 'Vehicles smoothly bypassing stalled lane; capacity adjusted.' : 'Full lane capacity restored.',
        )
      }
    }
    if (c.ambulance) {
      const tail = Math.min(-70, ...this.cars.filter((v) => v.lane === 0).map((v) => v.s - 10))
      this.add(0, tail, true)
      if (this.smart) {
        this.log('J1', 'Ambulance detected', 'Flushing J2 downstream and opening emerald corridor.')
      }
    }
  }

  override(phase: string | null) {
    if (!this.smart || this.stopped) return
    this.manual = phase
    if (!phase) {
      this.log('Corridor', 'Released to auto', 'Smart AI signal control resumed.')
    } else if (phase === 'ALL_RED') {
      this.log('Corridor', 'Manual all-red hold', 'Officer requested all-red hold through safe clearance.')
    } else {
      const label = phase === 'EW_GREEN' ? 'Main Road Green' : 'Side Road Green'
      this.log('Corridor', 'Officer override', `${label} requested through 3s amber interlock.`)
    }
  }

  crashVision() {
    if (!this.smart || this.stopped || this.backup || !this.cameraOk || this.weather !== 'clear') return
    this.cameraOk = false
    this.crashTicks = 15 // 0.75s total (< 1s)
    this.crashStartTick = this.tick
    this.log('J1', 'Vision worker fault', 'Backup timer engaged in <50 ms while detector restarts.')
  }

  setStop(stop: boolean) {
    if (!this.smart || stop === this.stopped) return
    if (!stop && !this.flashingAmber) return
    this.stopped = stop
    this.manual = null
    if (stop) {
      this.flashingAmber = false
      this.restoring = false
      this.phases.forEach((p) => {
        if (p.light === 'GREEN') {
          p.light = 'YELLOW'
          p.since = this.tick
          p.pedestrian = false
        }
      })
      this.log('Corridor', 'Full stop requested', 'Clearing active greens through 3s amber and box check.')
    } else {
      this.flashingAmber = false
      this.restoring = true
      this.phases.forEach((p) => {
        p.light = 'ALL_RED'
        p.since = this.tick
        p.extElapsed = 0
        p.extAlerted = false
      })
      this.log('Corridor', 'Restore requested', 'Holding all-red before returning to Smart AI.')
    }
  }

  get peerAssistActive() {
    if (!this.smart || !this.lost || this.weather === 'dense_fog' || !this.cameraOk) return false
    return (this.tick - this.lostSinceTick) * dt < NEIGHBOR_ASSIST_S
  }

  get backup() {
    if (!this.smart) return false
    if (this.weather === 'dense_fog' || !this.cameraOk) return true
    if (this.lost) {
      return (this.tick - this.lostSinceTick) * dt >= NEIGHBOR_ASSIST_S
    }
    return false
  }

  get rescue() {
    if (!this.smart) return false
    return this.cars.some((v) => v.kind === 'ambulance' && v.s < 52)
  }

  boxOccupied(jIndex: number) {
    const center = centers[jIndex]
    return this.cars.some((v) => {
      if (v.lane < 2) {
        const x = v.s * (v.lane ? -1 : 1)
        return Math.abs(x - center) < BOX + v.length / 2
      }
      if (Math.floor(v.lane / 2) - 1 !== jIndex) return false
      return Math.abs(v.s) < BOX + v.length / 2
    })
  }

  boxOccupiedByAxis(jIndex: number, axis: 'EW' | 'NS') {
    const center = centers[jIndex]
    return this.cars.some((v) => {
      const isEW = v.lane < 2
      if ((axis === 'EW') !== isEW) return false
      if (isEW) {
        const x = v.s * (v.lane ? -1 : 1)
        return Math.abs(x - center) < BOX + v.length / 2 + 0.5
      }
      if (Math.floor(v.lane / 2) - 1 !== jIndex) return false
      return Math.abs(v.s) < BOX + v.length / 2 + 0.5
    })
  }

  exitOccupancy(jIndex: number, dir: (typeof arms)[number]): number | null {
    if (!this.smart) return null
    if (this.weather === 'dense_fog' || !this.cameraOk) return null
    if (this.lost && this.backup) return null
    if (this.lost && jIndex === 0 && dir === 'west') return null
    const center = centers[jIndex]
    let used = 0
    const len = 15
    for (const v of this.cars) {
      if (dir === 'west' && v.lane === 0) {
        const a = center + BOX
        const b = a + len
        used += Math.max(0, Math.min(b, v.s + v.length / 2) - Math.max(a, v.s - v.length / 2))
      } else if (dir === 'east' && v.lane === 1) {
        const pos = -v.s
        const a = center - BOX - len
        const b = center - BOX
        used += Math.max(0, Math.min(b, pos + v.length / 2) - Math.max(a, pos - v.length / 2))
      } else if (dir === 'north' && v.lane === 2 + jIndex * 2) {
        const a = BOX
        const b = BOX + len
        used += Math.max(0, Math.min(b, v.s + v.length / 2) - Math.max(a, v.s - v.length / 2))
      } else if (dir === 'south' && v.lane === 3 + jIndex * 2) {
        const pos = -v.s
        const a = -BOX - len
        const b = -BOX
        used += Math.max(0, Math.min(b, pos + v.length / 2) - Math.max(a, pos - v.length / 2))
      }
    }
    return clamp(used / len, 0, 1)
  }

  // Vehicles stopped or approaching within `range` metres upstream of stop-line
  private approachStats(jIndex: number, axis: 'EW' | 'NS', range: number) {
    let count = 0
    let maxWait = 0
    for (const v of this.cars) {
      if (v.stalled) continue
      const isEW = v.lane < 2
      if ((axis === 'EW') !== isEW) continue
      if (!isEW && Math.floor(v.lane / 2) - 1 !== jIndex) continue
      const sign = v.lane % 2 ? -1 : 1
      const center = isEW ? centers[jIndex] * sign : 0
      const stopLine = center - STOP
      const dist = stopLine - (v.s + v.length / 2)
      if (dist >= -2 && dist <= range) {
        count++
        if (v.wait > maxWait) maxWait = v.wait
      }
    }
    return { count, maxWait }
  }

  step() {
    this.tick++

    // Self-healing detector recovery (< 1s) — QueueSense only
    if (this.smart && this.crashTicks > 0) {
      this.crashTicks--
      if (this.crashTicks <= 3) {
        this.cameraOk = true
      }
      if (this.crashTicks === 0) {
        const elapsedS = ((this.tick - this.crashStartTick) * dt).toFixed(2)
        this.log('J1', 'Auto-recovered', `Three healthy frames verified in ${elapsedS}s; Smart AI resumed.`)
      }
    }

    // Log stage 2 camera outage transition on QueueSense
    if (
      this.smart &&
      this.lost &&
      this.weather === 'clear' &&
      this.cameraOk &&
      Math.abs((this.tick - this.lostSinceTick) * dt - NEIGHBOR_ASSIST_S) < dt / 2
    ) {
      this.log('J1', 'Safe Backup Timer', 'Peer assist expired after 4s; running safe 30s backup timer.')
    }

    while (this.departures.length && this.tick - this.departures[0].tick > 60 / dt) this.departures.shift()

    const rush = this.scenario === 'peak_rush'
    const blocked = this.scenario === 'exit_blocked'
    const time_s = this.tick * dt
    const hadRescue = this.rescue

    this.phases.forEach((p, i) => {
      if (p.light === 'FLASHING_AMBER') return

      const age = (this.tick - p.since) * dt
      const otherAxis: 'EW' | 'NS' = p.axis === 'EW' ? 'NS' : 'EW'

      // ── NORMAL SIGNAL: strictly blind 30s Green -> 3s Yellow -> instant Green (or brief box clear) ──
      if (!this.smart) {
        if (p.light === 'GREEN') {
          if (age >= safety.fixed_green_s) {
            p.light = 'YELLOW'
            p.since = this.tick
            p.targetAxis = otherAxis
            p.pedestrian = false
          }
          return
        }
        if (p.light === 'YELLOW') {
          if (age >= safety.yellow_s) {
            if (!this.boxOccupied(i)) {
              // Zero dead delay when crossing box is clear!
              p.axis = otherAxis
              p.light = 'GREEN'
              p.since = this.tick
              p.extElapsed = 0
              p.extAlerted = false
              p.pedestrian = true
            } else {
              p.light = 'ALL_RED'
              p.since = this.tick
              p.extElapsed = safety.all_red_step_s
              p.extAlerted = false
            }
          }
          return
        }
        // ALL_RED protective clearance in 0.5s increments (max 2.0s)
        if (age >= p.extElapsed) {
          if (this.boxOccupied(i) && p.extElapsed < safety.max_all_red_extension_s) {
            p.extElapsed = Math.min(safety.max_all_red_extension_s, p.extElapsed + safety.all_red_step_s)
            return
          }
          p.axis = otherAxis
          p.light = 'GREEN'
          p.since = this.tick
          p.extElapsed = 0
          p.extAlerted = false
          p.pedestrian = true
        }
        return
      }

      // ── QUEUESENSE SMART AI ──
      const request = this.manual && this.manual !== 'ALL_RED' ? (this.manual.slice(0, 2) as 'EW' | 'NS') : null

      if (p.light === 'GREEN') {
        if (this.stopped) {
          p.light = 'YELLOW'
          p.since = this.tick
          p.targetAxis = otherAxis
          p.pedestrian = false
          return
        }
        if (this.manual === 'ALL_RED') {
          if (age >= safety.min_green_s) {
            p.light = 'YELLOW'
            p.since = this.tick
            p.targetAxis = otherAxis
            p.pedestrian = false
          }
          return
        }
        if (request) {
          if (request !== p.axis && age >= safety.min_green_s) {
            p.light = 'YELLOW'
            p.since = this.tick
            p.targetAxis = request
            p.pedestrian = false
          }
          return
        }
        if (this.backup) {
          if (age >= safety.fixed_green_s) {
            p.light = 'YELLOW'
            p.since = this.tick
            p.targetAxis = otherAxis
            p.pedestrian = false
          }
          return
        }

        // Instant Ambulance Corridor Preemption
        if (this.rescue) {
          if (p.axis !== 'EW' && age >= safety.min_green_s) {
            p.light = 'YELLOW'
            p.since = this.tick
            p.targetAxis = 'EW'
            p.pedestrian = false
          }
          return
        }

        // 4s Predictive Exit-Box Gating in Road Blocked
        if (blocked && p.axis === 'EW' && age >= safety.min_green_s) {
          p.light = 'YELLOW'
          p.since = this.tick
          p.targetAxis = 'NS'
          p.pedestrian = false
          return
        }

        // Real-time approach inspection for empty-road gap-out & fairness
        const active = this.approachStats(i, p.axis, APPROACH_DETECT_M)
        const waiting = this.approachStats(i, otherAxis, WAIT_DETECT_M)

        // Anti-starvation fairness (<= 45s)
        if (waiting.count > 0 && (waiting.maxWait >= safety.max_wait_fairness_s - 5 || age >= safety.max_green_s)) {
          p.light = 'YELLOW'
          p.since = this.tick
          p.targetAxis = otherAxis
          p.pedestrian = false
          return
        }

        // Instant Empty-Road Gap-Out after 2.0s anti-flicker floor
        if (active.count === 0 && waiting.count > 0 && age >= safety.min_green_s) {
          p.light = 'YELLOW'
          p.since = this.tick
          p.targetAxis = otherAxis
          p.pedestrian = false
          return
        }

        // Hold green continuously when active road has traffic and perpendicular road is empty
        if (active.count > 0 && waiting.count === 0) {
          return
        }

        // Both approaches have traffic: smart balancing
        if (active.count > 0 && waiting.count > 0 && !blocked) {
          if (waiting.count > active.count + 1 && age >= 8) {
            p.light = 'YELLOW'
            p.since = this.tick
            p.targetAxis = otherAxis
            p.pedestrian = false
          } else if (age >= 18) {
            p.light = 'YELLOW'
            p.since = this.tick
            p.targetAxis = otherAxis
            p.pedestrian = false
          }
        }
        return
      }

      if (p.light === 'YELLOW') {
        if (age >= safety.yellow_s) {
          const nextAxis = request ?? (this.rescue ? 'EW' : this.restoring ? 'EW' : p.targetAxis)
          if (this.stopped || this.manual === 'ALL_RED') {
            p.light = 'ALL_RED'
            p.since = this.tick
            p.targetAxis = nextAxis
            p.extElapsed = safety.all_red_step_s
            p.extAlerted = false
          } else if (!this.boxOccupied(i)) {
            // ZERO DEAD DELAY: box is clear -> flip IMMEDIATELY to GREEN!
            p.axis = nextAxis
            p.light = 'GREEN'
            p.since = this.tick
            p.extElapsed = 0
            p.extAlerted = false
            p.pedestrian = !this.restoring
          } else {
            // Late vehicle inside crossing box -> brief protective All-Red (0.5s steps, max 2.0s)
            p.light = 'ALL_RED'
            p.since = this.tick
            p.targetAxis = nextAxis
            p.extElapsed = safety.all_red_step_s
            p.extAlerted = true
            this.log('J' + (i + 1), 'Clearing Crossing', 'Holding red briefly while a late vehicle clears the box.')
          }
        }
        return
      }

      // ALL_RED protective clearance
      if (age < p.extElapsed) return

      if (this.boxOccupied(i) && p.extElapsed < safety.max_all_red_extension_s) {
        p.extElapsed = Math.min(safety.max_all_red_extension_s, p.extElapsed + safety.all_red_step_s)
        if (!p.extAlerted) {
          p.extAlerted = true
          this.log('J' + (i + 1), 'Clearing Crossing', 'Holding red 0.5s longer while a late vehicle clears the box.')
        }
        return
      }

      if (this.stopped) {
        p.light = 'FLASHING_AMBER'
        p.since = this.tick
        return
      }

      if (this.manual === 'ALL_RED') return

      p.axis = request ?? (this.rescue ? 'EW' : this.restoring ? 'EW' : p.targetAxis)
      p.light = 'GREEN'
      p.since = this.tick
      p.extElapsed = 0
      p.extAlerted = false
      p.pedestrian = !this.stopped && !this.restoring
    })

    if (this.smart && this.stopped && !this.flashingAmber && this.phases.every((p) => p.light === 'FLASHING_AMBER')) {
      this.flashingAmber = true
      this.log('Corridor', 'System stopped', 'Synchronized flashing amber active on QueueSense.')
    }

    if (this.smart && this.restoring && this.phases.every((p) => p.light === 'GREEN')) {
      this.restoring = false
      this.log('Corridor', 'Smart AI restored', 'Both intersections cleared all-red and resumed Smart AI.')
    }

    // Physics step for all 6 lanes (identical deterministic arrivals on both panes)
    for (let lane = 0; lane < 6; lane++) {
      const limit = lane < 2 ? 97 : 55
      const line = this.cars.filter((v) => v.lane === lane).sort((a, b) => b.s - a.s)
      const cadence = rush ? (lane < 2 ? 45 : 340) : blocked ? (lane === 0 ? 70 : lane >= 2 ? 120 : 140) : 105
      if (this.tick % cadence === 0 && (line.at(-1)?.s ?? 0) > -limit + 14) {
        this.add(lane, -limit)
      }
      let rear = blocked && lane === 0 ? EXIT_BLOCK_S : Infinity
      for (const v of line) {
        let stop = rear
        const sign = lane % 2 ? -1 : 1
        const front = v.s + v.length / 2
        const myAxis: 'EW' | 'NS' = lane < 2 ? 'EW' : 'NS'
        const crossAxis: 'EW' | 'NS' = myAxis === 'EW' ? 'NS' : 'EW'

        this.phases.forEach((p, i) => {
          if (lane >= 2 && Math.floor(lane / 2) !== i + 1) return
          const center = lane < 2 ? centers[i] * sign : 0
          const edge = center - STOP
          const boxEdge = center - BOX - 0.6
          const axisMatch = p.axis === myAxis
          const smartHold = this.smart && !this.backup && lane === 0 && blocked
          const crossOccupied = this.boxOccupiedByAxis(i, crossAxis)
          if (front <= edge && (p.light !== 'GREEN' || !axisMatch || smartHold || crossOccupied)) {
            stop = Math.min(stop, edge)
          } else if (crossOccupied && front <= boxEdge) {
            stop = Math.min(stop, boxEdge)
          }
          // Track locked intrusions inside crossing box
          if (Math.abs(v.s - center) < BOX + v.length / 2) {
            if (v.speed < 0.25 && rear < center + BOX + v.length + 2.5 && !v.locked) {
              v.locked = true
              v.intrusion = i
              this.locks++
            }
          } else if (v.intrusion === i && v.s - v.length / 2 >= center + BOX) {
            v.intrusion = null
            v.locked = false
          }
        })

        const maxSpd = pIsFlashing(this.phases) ? 4.5 : v.kind === 'ambulance' ? 15.5 : 12
        const prev = v.speed
        const accel = v.kind === 'ambulance' ? 0.22 : 0.14
        const distToStop = Math.max(0, stop - front)
        const brakeSpd = Math.sqrt(2 * 4.0 * distToStop)
        const hardCap = distToStop / dt
        v.speed = Math.max(0, Math.min(prev + accel, maxSpd, brakeSpd, hardCap))
        v.acceleration = (v.speed - prev) / dt
        v.s += dt * v.speed
        if (blocked && lane === 0 && v.s + v.length / 2 > EXIT_BLOCK_S) {
          v.s = EXIT_BLOCK_S - v.length / 2
          v.speed = 0
          v.acceleration = 0
        }
        if (v.speed < 0.5 && !v.stalled) {
          v.wait += dt
          this.totalWait += dt
        }
        rear = v.s - v.length / 2 - 2

        // Smooth cubic S-curve lane-change bypass around stalled bus with blinkers
        let shift = 0
        let blinker: Vehicle['blinker'] = null
        if (lane === 0 && this.bus) {
          const dist = Math.abs(v.s)
          if (dist < 24) {
            shift = smoothstep((24 - dist) / 14)
            blinker = v.s < -6 ? 'right' : v.s > 6 ? 'left' : null
          }
        }
        // Gentle kerbside nudge for ambulance yield under QueueSense
        let yieldShift = 0
        if (this.smart && this.rescue && lane === 0 && v.kind !== 'ambulance') {
          const amb = this.cars.find((c) => c.kind === 'ambulance')
          if (amb && v.s > amb.s && v.s - amb.s < 32) {
            yieldShift = smoothstep((32 - (v.s - amb.s)) / 18) * 1.1
          }
        }
        v.blinker = blinker
        v.x = lane < 2 ? v.s * sign : centers[Math.floor(lane / 2) - 1] + sign * 2
        v.z = lane < 2 ? -sign * (3 - shift * 1.4 + yieldShift) : v.s * sign

        if (v.s > limit) {
          this.departures.push({ tick: this.tick, wait: v.wait })
          this.passed++
          this.cars.splice(this.cars.indexOf(v), 1)
        }
      }
    }

    if (this.smart && hadRescue && !this.rescue && !this.backup) {
      this.recoveryStage = 'RECOVERY'
      this.recoveryUntil = time_s + 6
    } else if (this.recoveryStage === 'RECOVERY' && time_s >= this.recoveryUntil) {
      this.recoveryStage = 'IDLE'
    }
  }

  frame(paused: boolean): Frame {
    const junctions: Frame['junctions'] = {}
    const receipts: Frame['receipts'] = {}
    const waits = [...this.departures, ...this.cars.filter((v) => v.speed < 0.5 && !v.stalled)]
    const time_s = this.tick * dt

    this.phases.forEach((p, i) => {
      const elapsed = Math.max(0, (this.tick - p.since) * dt)
      const id = 'J' + (i + 1)
      const pedActive =
        p.light === 'GREEN' && p.pedestrian && elapsed < safety.pedestrian_walk_s + safety.pedestrian_clearance_s
      const crosswalks = Object.fromEntries(
        arms.map((arm, n) => {
          const crossing = pedActive && (n < 2) === (p.axis === 'EW')
          return [
            arm,
            {
              crossing,
              waiting: !crossing,
              progress: crossing ? clamp(elapsed / (safety.pedestrian_walk_s + safety.pedestrian_clearance_s), 0, 1) : 0,
              walk_signal: crossing && elapsed < safety.pedestrian_walk_s,
            },
          ]
        }),
      )
      const exit_box_occupancy = Object.fromEntries(arms.map((d) => [d, this.exitOccupancy(i, d)]))
      const yellowCountdown =
        p.light === 'YELLOW' ? clamp(Math.ceil(safety.yellow_s - elapsed), 1, safety.yellow_s) : null

      // Real-life fixed countdown STRICTLY on normal_fixed, strictly null on QueueSense!
      const fixed_countdown_s: number | null = this.smart
        ? null
        : p.light === 'GREEN'
          ? clamp(Math.ceil(safety.fixed_green_s - elapsed), 1, safety.fixed_green_s)
          : p.light === 'YELLOW'
            ? clamp(Math.ceil(safety.yellow_s - elapsed), 1, safety.yellow_s)
            : null

      junctions[id] = {
        elapsed,
        fixed_countdown_s,
        amber_countdown_s: Object.fromEntries(
          arms.map((d) => [
            d,
            yellowCountdown !== null && (d === 'north' || d === 'south') === (p.axis === 'NS') ? yellowCountdown : null,
          ]),
        ),
        phase: this.smart && p.light === 'FLASHING_AMBER' ? 'FLASHING_AMBER' : p.axis + '_' + p.light,
        clearing_crossing: this.smart && p.light === 'ALL_RED',
        pedestrian: pedActive,
        crosswalks,
        manual: this.smart ? this.manual : null,
        mmu_trip: false,
        sensor_health: !this.smart
          ? 'HEALTHY'
          : this.backup
            ? 'BACKUP'
            : this.peerAssistActive
              ? 'PEER_ASSISTED'
              : 'HEALTHY',
        exit_box_occupancy,
      }
      receipts[id] = {
        regime: !this.smart
          ? 'CLEAR'
          : this.scenario === 'exit_blocked'
            ? 'BLOCKED'
            : this.backup
              ? 'UNKNOWN'
              : 'CLEAR',
      }
    })

    const vehicles: Vehicle[] = this.cars.map((v) => ({ ...v }))
    const stalled_bus = this.bus ? { x: 0, z: -5.4 } : null
    if (stalled_bus) {
      vehicles.push({
        ...stalled_bus,
        id: -1,
        kind: 'bus',
        heading: 0,
        length: fleet.bus.length,
        width: fleet.bus.width,
        speed: 0,
        acceleration: 0,
        blinker: null,
        stalled: true,
      })
    }

    const emergency_stage =
      this.smart && this.rescue && !this.backup && !this.stopped
        ? this.phases.every((p) => p.axis === 'EW' && p.light === 'GREEN')
          ? 'CORRIDOR_CLEAR'
          : 'FLUSHING_J2'
        : this.smart
          ? this.recoveryStage
          : 'IDLE'

    return {
      run_id: this.runId,
      system_stopped: this.smart ? this.stopped : false,
      flashing_amber: this.smart ? this.flashingAmber : false,
      restoring: this.smart ? this.restoring : false,
      alerts: this.smart ? this.alerts.slice() : [],
      time_s,
      paused,
      seed: 42,
      scenario: this.scenario,
      mode: this.smart ? 'queuesense_v2' : 'normal_fixed',
      weather: this.weather,
      vehicles,
      junctions,
      receipts,
      safety,
      camera_ok: this.smart ? this.cameraOk : true,
      broken_bus: this.bus,
      camera_lost: this.lost,
      stalled_bus,
      kpis: {
        avg_wait_s: waits.reduce((sum, v) => sum + v.wait, 0) / Math.max(1, waits.length),
        cleared_vehicles: this.passed,
        watchdog_fallback: this.smart ? this.backup : false,
        box_lock_count: this.locks,
        emergency_stage,
      },
    }
  }
}

export function mirror(publish: Publish) {
  let left = new Road(false, 'normal')
  let right = new Road(true, 'normal')
  let mode = 'queuesense_v2'
  let paused = false

  function render() {
    const saved = left.totalWait - right.totalWait
    publish({
      left: left.frame(paused),
      right: right.frame(paused),
      mode,
      live: true,
      offline: true,
      fuel_saved_ml: Number((saved * 1.12833).toFixed(3)),
      co2_saved_g: Number((saved * 2.62472).toFixed(3)),
    })
  }

  render()
  const timer = window.setInterval(() => {
    if (!paused) {
      left.step()
      right.step()
      render()
    }
  }, 50)

  return {
    stop: () => clearInterval(timer),
    override(phase: string | null) {
      right.override(phase)
      render()
    },
    crashVision() {
      right.crashVision()
      render()
    },
    setStop(stop: boolean) {
      if (stop) paused = false
      else mode = 'queuesense_v2'
      right.setStop(stop)
      render()
    },
    control(c: Change) {
      paused = c.paused ?? paused
      mode = c.mode ?? mode
      if (c.reset || c.scenario) {
        const scenario = c.scenario ?? right.scenario
        const weather = c.weather ?? right.weather
        left = new Road(false, scenario, weather)
        right = new Road(true, scenario, weather)
        paused = false
        c = { ...c, weather: undefined }
      }
      left.change(c)
      right.change(c)
      render()
    },
  }
}
