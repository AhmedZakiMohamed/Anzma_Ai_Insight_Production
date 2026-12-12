import { Component, type ReactNode } from 'react'
import { ErrorState } from '@/components/states'

/** One widget that throws while rendering must not take the dashboard down. */
export class WidgetBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    return this.state.failed
      ? <ErrorState bare onRetry={() => this.setState({ failed: false })} />
      : this.props.children
  }
}
