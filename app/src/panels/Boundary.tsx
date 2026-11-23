import { Component, type ReactNode } from 'react';

/**
 * One panel failing must not blank the app (a result with an unexpected
 * shape did exactly that: React error #31 took the whole window down).
 * The panel says what broke and offers to try again; the rest keeps working.
 */
export class Boundary extends Component<{ name: string; children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error) { console.error(`[${this.props.name}] ${error.message}`); }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="boundary" role="alert">
        <strong>The {this.props.name} could not be drawn.</strong>
        <span>{this.state.error.message.slice(0, 200)}</span>
        <button className="ghost-btn" onClick={() => this.setState({ error: null })}>Try again</button>
      </div>
    );
  }
}
