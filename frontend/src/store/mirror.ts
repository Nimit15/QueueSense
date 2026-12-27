import type { Change, Frame, Vehicle, useCorridorStore } from './useCorridorStore'

const safety = {
  min_green_s: 10,
  max_green_s: 60,
  yellow_s: 5,
  all_red_s: 2,
  pedestrian_walk_s: 7,
  pedestrian_clearance_s: 5,
}
const arms = ['north', 'south', 'west', 'east']
const centers = [-42, 42]
const dt = 0.05
type Car = Vehicle & { lane: number; s: number; wait: number }
type Publish = typeof useCorridorStore.setState

// Local lane simulation. Both policies receive the same deterministic arrivals.
class Road {
  cars: Car[] = []
  tick = 0
  passed = 0
  departures: { tick: number; wait: number }[] = []
  serial = 0
  weather = 'clear'
  lost = false
  bus = false
  manual: string | null = null
  phases = centers.map(() => ({ axis: 'EW', light: 'GREEN', since: 0 }))
  constructor(
    readonly smart: boolean,
    readonly scenario: string,
  ) {
    for (let lane = 0; lane < 6; lane++) {
      const positions =
        lane < 2 ? [86, 65, 25, 1, -25, -62, -85] : scenario === 'peak_rush' ? [45] : [45, -19, -36]
      for (const s of positions) this.add(lane, s)
    }
    if (scenario === 'peak_rush') this.phases.forEach((p) => (p.axis = 'NS'))
    const seconds = scenario === 'peak_rush' ? 28 : scenario === 'exit_blocked' ? 25 : 6
    for (let i = 0; i < seconds / dt; i++) this.step()
  }
  add(lane: number, s: number, rescue = false) {
    const id = ++this.serial
    const kind = rescue ? 'ambulance' : (['car', 'auto', 'car', 'two_wheeler', 'bus'] as const)[id % 5]
    this.cars.push({
      id,
      lane,
      kind,
      s,
      x: lane < 2 ? s * (lane ? -1 : 1) : centers[Math.floor(lane / 2) - 1] + (lane % 2 ? -2 : 2),
      z: lane < 2 ? (lane ? 3 : -3) : s * (lane % 2 ? -1 : 1),
      heading: [0, Math.PI, -Math.PI / 2, Math.PI / 2][lane < 2 ? lane : 2 + (lane % 2)],
      width: kind === 'bus' ? 2.55 : 1.8,
      length: kind === 'bus' ? 11 : kind === 'ambulance' ? 5.8 : 4.5,
      speed: 7,
      acceleration: 0,
      blinker: null,
      stalled: false,
      wait: 0,
    })
  }
  change(c: Change) {
    this.weather = c.weather ?? this.weather
    this.lost = c.camera_lost ?? this.lost
    this.bus = c.broken_bus ?? this.bus
    if (c.ambulance)
      this.add(0, Math.min(-70, ...this.cars.filter((v) => v.lane === 0).map((v) => v.s - 12)), true)
  }
  get backup() {
    return this.weather === 'dense_fog' || (!this.smart && this.lost)
  }
  get rescue() {
    return this.cars.some((v) => v.kind === 'ambulance' && v.s < 52)
  }
  step() {
    this.tick++
    while (this.departures.length && this.tick - this.departures[0].tick > 60 / dt) this.departures.shift()
    const rush = this.scenario === 'peak_rush',
      blocked = this.scenario === 'exit_blocked'
    this.phases.forEach((p, i) => {
      const age = (this.tick - p.since) * dt
      const side = this.cars.some((v) => Math.floor(v.lane / 2) === i + 1 && v.s < 0 && v.s > -34)
      const main = this.cars.some((v) => v.lane < 2 && Math.abs(v.s * (v.lane ? -1 : 1) - centers[i]) < 45)
      const prefer = this.rescue
        ? 'EW'
        : blocked || (side && !main)
          ? 'NS'
          : main && !side
            ? 'EW'
            : p.axis === 'EW'
              ? 'NS'
              : 'EW'
      const request = this.manual?.slice(0, 2)
      if (this.manual === 'ALL_RED' && p.light === 'ALL_RED') return
      const duration = request
        ? request === p.axis
          ? 60
          : 12
        : this.smart && !this.backup
          ? p.axis === prefer
            ? 60
            : 12
          : 38
      if (age < (p.light === 'GREEN' ? duration : p.light === 'YELLOW' ? 5 : 2)) return
      if (p.light === 'ALL_RED') p.axis = request ?? (p.axis === 'NS' ? 'EW' : 'NS')
      p.light = p.light === 'GREEN' ? 'YELLOW' : p.light === 'YELLOW' ? 'ALL_RED' : 'GREEN'
      p.since = this.tick
    })
    for (let lane = 0; lane < 6; lane++) {
      const limit = lane < 2 ? 97 : 55
      const line = this.cars.filter((v) => v.lane === lane).sort((a, b) => b.s - a.s)
      if (this.tick % (rush ? (lane < 2 ? 45 : 340) : 105) === 0 && (line.at(-1)?.s ?? 0) > -limit + 14)
        this.add(lane, -limit)
      let rear = blocked && lane === 0 ? 96 : Infinity
      for (const v of line) {
        let stop = rear
        const sign = lane % 2 ? -1 : 1
        const front = v.s + v.length / 2
        this.phases.forEach((p, i) => {
          if (lane >= 2 && Math.floor(lane / 2) !== i + 1) return
          const edge = (lane < 2 ? centers[i] * sign : 0) - 11
          if (
            front <= edge &&
            (p.light !== 'GREEN' ||
              p.axis !== (lane < 2 ? 'EW' : 'NS') ||
              (this.smart && !this.backup && lane === 0 && blocked))
          )
            stop = Math.min(stop, edge)
        })
        v.speed = Math.max(0, Math.min(v.speed + 0.14, 12, (stop - front) / dt))
        v.s += dt * v.speed
        if (v.speed < 0.5 && !v.stalled) v.wait += dt
        rear = v.s - v.length / 2 - 2
        const shift = lane === 0 && this.bus ? Math.min(1, Math.max(0, (24 - Math.abs(v.s)) / 14)) : 0
        v.x = lane < 2 ? v.s * sign : centers[Math.floor(lane / 2) - 1] + sign * 2
        v.z = lane < 2 ? -sign * (3 - shift * 1.4) : v.s * sign
        if (v.s > limit) {
          this.departures.push({ tick: this.tick, wait: v.wait })
          this.passed++
          this.cars.splice(this.cars.indexOf(v), 1)
        }
      }
    }
  }
  frame(paused: boolean): Frame {
    const junctions: Frame['junctions'] = {},
      receipts: Frame['receipts'] = {}
    const waits = [...this.departures, ...this.cars.filter((v) => v.speed < 0.5 && !v.stalled)]
    const time_s = this.tick * dt
    this.phases.forEach((p, i) => {
      const elapsed = (this.tick - p.since) * dt,
        id = 'J' + (i + 1)
      const pedestrian = p.light === 'GREEN' && elapsed < 12
      const crosswalks = Object.fromEntries(
        arms.map((arm, n) => {
          const crossing = pedestrian && n < 2 === (p.axis === 'EW')
          return [
            arm,
            {
              crossing,
              waiting: !crossing,
              progress: crossing ? elapsed / 12 : 0,
              walk_signal: crossing && elapsed < 7,
            },
          ]
        }),
      )
      junctions[id] = {
        elapsed,
        amber_countdown_s: Object.fromEntries(['north','south','west','east'].map((d,k) => [
          d, p.light === 'YELLOW' && (k < 2) === (p.axis === 'NS') ? Math.ceil(5 - elapsed) : null,
        ])),
        phase: p.axis + '_' + p.light,
        pedestrian,
        crosswalks,
        manual: this.manual,
        mmu_trip: false,
        sensor_health: this.backup ? 'BACKUP' : this.lost && !i ? 'PEER_ASSISTED' : 'HEALTHY',
        exit_box_occupancy: {},
      }
      receipts[id] = {
        regime: this.scenario === 'exit_blocked' ? 'BLOCKED' : 'CLEAR',
      }
    })
    const vehicles: Vehicle[] = this.cars.map((v) => ({ ...v }))
    const stalled_bus = this.bus ? { x: 0, z: -5.4 } : null
    if (stalled_bus)
      vehicles.push({
        ...stalled_bus,
        id: -1,
        kind: 'bus',
        heading: 0,
        length: 11,
        width: 2.55,
        speed: 0,
        acceleration: 0,
        blinker: null,
        stalled: true,
      })
    return {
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
      broken_bus: this.bus,
      camera_lost: this.lost,
      stalled_bus,
      kpis: {
        avg_wait_s: waits.reduce((sum, v) => sum + v.wait, 0) / Math.max(1, waits.length),
        cleared_vehicles: this.passed,
        watchdog_fallback: this.backup,
        box_lock_count: this.cars.filter(
          (v) => v.speed < 0.2 && v.lane < 2 && Math.abs(Math.abs(v.s) - 42) < 7,
        ).length,
        emergency_stage:
          this.smart && this.rescue && !this.backup
            ? this.phases.every((p) => p.axis === 'EW' && p.light === 'GREEN')
              ? 'CORRIDOR_CLEAR'
              : 'FLUSHING_J2'
            : 'IDLE',
      },
    }
  }
}
export function mirror(publish: Publish) {
  let left = new Road(false, 'normal'),
    right = new Road(true, 'normal'),
    mode = 'queuesense_v2',
    paused = false
  function render() {
    publish({
      left: left.frame(paused),
      right: right.frame(paused),
      mode,
      live: true,
      offline: true,
      fuel_saved_ml: null,
      co2_saved_g: null,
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
      const road = mode === 'normal_fixed' ? left : right
      road.manual = phase
      render()
    },
    control(c: Change) {
      paused = c.paused ?? paused
      mode = c.mode ?? mode
      if (c.reset || c.scenario) {
        const scenario = c.scenario ?? right.scenario
        c = { weather: right.weather, ...c }
        left = new Road(false, scenario)
        right = new Road(true, scenario)
      }
      left.change(c)
      right.change(c)
      render()
    },
  }
}
