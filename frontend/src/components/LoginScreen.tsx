import { useState } from 'react'
import { Command, KeyRound, Lock, Moon, ShieldCheck, Sun, UserCheck } from 'lucide-react'
import { useAuth } from './AuthContext'
import { useTheme } from './ThemeContext'

const DEMO_ACCOUNTS = [
  {
    username: 'supervisor.ops',
    password: 'supervisor123',
    role: 'SUPERVISOR',
    desc: 'Batches, Hard Hold, Split Dispatch, CSV Sync & AI Decisions',
  },
  {
    username: 'scanner.dock',
    password: 'scanner123',
    role: 'SCANNER',
    desc: 'Read telemetry, scan barcodes & dock CV inspection only',
  },
  {
    username: 'admin.ops',
    password: 'admin123',
    role: 'ADMIN',
    desc: 'Full supervisor access + ML retraining & user management',
  },
]

export function LoginScreen() {
  const { login } = useAuth()
  const { theme, toggleTheme } = useTheme()
  const [username, setUsername] = useState('supervisor.ops')
  const [password, setPassword] = useState('supervisor123')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setSubmitting(true)
    try {
      await login(username, password)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Sign-in failed')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="auth-shell">
      <div className="auth-topbar">
        <div className="brand">
          <div className="brandmark">
            <Command size={18} />
          </div>
          <div>
            <b>
              SMARTLM<span>AI</span>
            </b>
            <small>FREIGHT_COMMAND · RBAC ACCESS</small>
          </div>
        </div>
        <button
          type="button"
          className="theme-toggle"
          onClick={toggleTheme}
          aria-label="Toggle light and dark theme"
        >
          {theme === 'light' ? <Moon size={14} /> : <Sun size={14} />}
          <span>{theme === 'light' ? 'Dark' : 'Light'}</span>
        </button>
      </div>

      <div className="auth-card panel">
        <div className="auth-head">
          <div className="metricicon teal">
            <ShieldCheck size={20} />
          </div>
          <div>
            <small className="eyebrow">OPERATIONAL SECURITY · SIGNED BEARER TOKENS</small>
            <h1>Sign in to SmartLM Hub</h1>
            <p>
              All state transitions, Hard Holds, Split Dispatches, CSV imports, and audit events are attributed directly to your signed session token.
            </p>
          </div>
        </div>

        <form className="stack mt-sm" onSubmit={handleSubmit}>
          <label className="stack-label">
            <span>Operator Username</span>
            <div className="search auth-input">
              <UserCheck size={14} />
              <input
                autoFocus
                required
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="supervisor.ops"
              />
            </div>
          </label>
          <label className="stack-label">
            <span>Password</span>
            <div className="search auth-input">
              <Lock size={14} />
              <input
                type="password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Enter password…"
              />
            </div>
          </label>

          {error && <div className="error">{error}</div>}

          <button type="submit" className="btn primary full-width" disabled={submitting}>
            <KeyRound size={15} />
            {submitting ? 'Authenticating…' : 'Sign in to hub console'}
          </button>
        </form>

        <div className="auth-demo-box mt-sm">
          <small className="eyebrow">SYNTHETIC DEMO CREDENTIALS (CLICK TO FILL)</small>
          <div className="auth-role-list">
            {DEMO_ACCOUNTS.map((acc) => (
              <button
                key={acc.username}
                type="button"
                className="auth-role-btn"
                onClick={() => {
                  setUsername(acc.username)
                  setPassword(acc.password)
                  setError(null)
                }}
              >
                <div>
                  <span className="mono">{acc.username}</span>
                  <span className="mono-chip">{acc.role}</span>
                </div>
                <small>{acc.desc}</small>
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
