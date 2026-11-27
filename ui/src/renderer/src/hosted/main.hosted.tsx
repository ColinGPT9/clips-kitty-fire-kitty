/// <reference types="vite/client" />
/** Clips Kitty Fire Kitty's entry: the hosted web page (hosted.html). The desktop app's
 *  entry is main.tsx and never imports this file, and this file never imports
 *  App.tsx, so the two builds stay apart. Only this entry loads the fire
 *  colours. */
import React from 'react'
import ReactDOM from 'react-dom/client'
import '../theme.css'
import './fireTheme.css'
import { t } from '../lib/i18n'
import { installBrowserShim } from '../lib/browserShim'
import HostedApp from './HostedApp'

// Shared components ask window.studio for desktop things; in a browser the
// shim answers with safe stand-ins.
installBrowserShim()

/** A crash in the page shows a way back, never a blank page. */
class Boundary extends React.Component<{ children: React.ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }
  static getDerivedStateFromError(error: Error): { error: Error } {
    return { error }
  }
  componentDidCatch(error: Error): void {
    console.error('Clips Kitty Fire Kitty crashed:', error)
  }
  render(): React.ReactNode {
    if (!this.state.error) return this.props.children
    return (
      <div className="min-h-screen flex items-center justify-center p-6 bg-base text-ink">
        <div className="card max-w-md space-y-3">
          <h1 className="text-xl font-bold">{t('Clips Kitty Fire Kitty hit a problem')}</h1>
          <p className="text-sm text-muted">{this.state.error.message}</p>
          <button className="btn-accent" onClick={() => location.reload()}>
            {t('Reload the page')}
          </button>
        </div>
      </div>
    )
  }
}

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <Boundary>
      <HostedApp />
    </Boundary>
  </React.StrictMode>
)
