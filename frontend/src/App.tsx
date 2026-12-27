import { Component, useEffect, type ReactNode } from 'react'
import { connect, useCorridorStore } from './store/useCorridorStore'
import { CorridorScene } from './scene/CorridorScene'
import { Hud } from './components/Hud'

class Recovery extends Component<{ children: ReactNode }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    return this.state.failed ? (
      <button className="glass recover" onClick={() => this.setState({ failed: false })}>
        View interrupted · Retry
      </button>
    ) : this.props.children
  }
}
export default function App() {
  return <Recovery><Dashboard /></Recovery>
}
function Dashboard() {
  useEffect(connect, [])
  const split = useCorridorStore((s) => s.split)
  const fixed = useCorridorStore((s) => s.mode === 'normal_fixed')
  const theme = useCorridorStore((s) => s.theme)
  return (
    <main data-theme={theme}>
      {split && <Recovery><CorridorScene side="left" split /></Recovery>}
      <Recovery><CorridorScene side={!split && fixed ? 'left' : 'right'} split={split} /></Recovery>
      <Hud />
    </main>
  )
}
