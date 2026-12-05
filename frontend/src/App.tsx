import { useEffect, useState } from 'react'
import { NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import {
  Activity,
  Boxes,
  ChevronRight,
  Command,
  LayoutDashboard,
  LogOut,
  Moon,
  Package,
  Search,
  ShieldCheck,
  Sun,
  TrendingUp,
  UserCheck,
} from 'lucide-react'
import { getSummary } from './api'
import { AuthProvider, useAuth } from './components/AuthContext'
import { CommandPalette } from './components/CommandPalette'
import { LoginScreen } from './components/LoginScreen'
import { ThemeProvider, useTheme } from './components/ThemeContext'
import { ToastProvider } from './components/ToastContext'
import Dashboard from './pages/Dashboard'
import ShipmentsPage from './pages/ShipmentsPage'
import ShipmentDetailPage from './pages/ShipmentDetailPage'
import DispatchValidationPage from './pages/DispatchValidationPage'
import AuditLogPage from './pages/AuditLogPage'
import AnalyticsPage from './pages/AnalyticsPage'
import CustomerConfirmPage from './pages/CustomerConfirmPage'
import OutcomeScorecardPage from './pages/OutcomeScorecardPage'

function Shell({ children }: { children: React.ReactNode }) {
  const location = useLocation()
  const [paletteOpen, setPaletteOpen] = useState(false)
  const { theme, toggleTheme } = useTheme()
  const { user, logout } = useAuth()
  const summaryQ = useQuery({ queryKey: ['summary'], queryFn: getSummary })
  const summary = summaryQ.data

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setPaletteOpen((prev) => !prev)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])

  const routeLabel = location.pathname.startsWith('/dispatch')
    ? 'DISPATCH_VALIDATION'
    : location.pathname.startsWith('/scorecard')
      ? 'OUTCOME_SCORECARD'
      : location.pathname.startsWith('/analytics')
        ? 'ANALYTICS_ML'
        : location.pathname.startsWith('/shipments/')
          ? 'LOAD_PROFILE'
          : location.pathname.startsWith('/shipments')
            ? 'FREIGHT_QUEUE'
            : location.pathname.startsWith('/audit')
              ? 'AUDIT_STREAM'
              : 'OPERATIONS_COMMAND'

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brandmark">
            <Command size={18} />
          </div>
          <div>
            <b>
              SMARTLM<span>AI</span>
            </b>
            <small>FREIGHT_COMMAND · v2</small>
          </div>
        </div>

        <label>OPS_NAV</label>
        <NavLink className={({ isActive }) => (isActive ? 'nav active' : 'nav')} to="/" end>
          <LayoutDashboard size={15} />
          <span>Operations command</span>
          {summary && <i className="nav-badge">{summary.total_at_hub}</i>}
        </NavLink>
        <NavLink className={({ isActive }) => (isActive ? 'nav active' : 'nav')} to="/shipments">
          <Package size={15} />
          <span>Freight queue</span>
          {summary && summary.dispatch_blocked > 0 && (
            <i className="nav-badge warn">{summary.dispatch_blocked}</i>
          )}
        </NavLink>
        <NavLink className={({ isActive }) => (isActive ? 'nav active' : 'nav')} to="/dispatch">
          <Boxes size={15} />
          <span>Dispatch validation</span>
          {summary && <i className="nav-badge accent">{summary.open_batches}</i>}
        </NavLink>
        <NavLink className={({ isActive }) => (isActive ? 'nav active' : 'nav')} to="/audit">
          <ShieldCheck size={15} />
          <span>Supervisor audit</span>
        </NavLink>

        <label className="nav-section-gap">TELEMETRY_LAB</label>
        <NavLink className={({ isActive }) => (isActive ? 'nav active' : 'nav')} to="/analytics">
          <Activity size={15} />
          <span>Analytics &amp; ML</span>
          <i className="nav-badge accent">AI</i>
        </NavLink>
        <NavLink className={({ isActive }) => (isActive ? 'nav active' : 'nav')} to="/scorecard">
          <TrendingUp size={15} />
          <span>Outcome scorecard</span>
          <i className="nav-badge accent">6</i>
        </NavLink>

        <button
          type="button"
          className="cmd-trigger-side"
          onClick={() => setPaletteOpen(true)}
        >
          <Search size={13} />
          <span>Quick command</span>
          <kbd>Ctrl K</kbd>
        </button>

        <div className="sidefoot">
          <span className="pulse-dot" /> Synthetic demo live
          <small>PHASES 1–7 · LIGHT &amp; DARK READY</small>
        </div>
      </aside>

      <main>
        <header className="top">
          <span className="top-crumb">
            SMARTLM <ChevronRight size={13} /> <b>{routeLabel}</b>
          </span>
          <div className="top-right">
            <button
              type="button"
              className="cmd-trigger"
              onClick={() => setPaletteOpen(true)}
            >
              <Search size={13} />
              <span>Jump to AWB or batch…</span>
              <kbd>Ctrl K</kbd>
            </button>
            <button
              type="button"
              className="theme-toggle"
              onClick={toggleTheme}
              aria-label="Toggle light and dark theme"
            >
              {theme === 'light' ? <Moon size={14} /> : <Sun size={14} />}
              <span>{theme === 'light' ? 'Dark' : 'Light'}</span>
            </button>
            <div className="top-live">
              <i className="pulse-dot" />
              <span>{summary?.business_date ?? '2025-08-09'} · HUB-BLR-01</span>
            </div>
            {user && (
              <div className="user-session-pill" title={user.full_name}>
                <UserCheck size={13} />
                <span className="mono">{user.username}</span>
                <span className="role-pill">{user.role.toUpperCase()}</span>
                <button
                  type="button"
                  className="icon-btn"
                  onClick={logout}
                  title="Sign out"
                  aria-label="Sign out"
                >
                  <LogOut size={13} />
                </button>
              </div>
            )}
          </div>
        </header>

        <nav className="mobile-nav" aria-label="Mobile workspace navigation">
          <NavLink className={({ isActive }) => (isActive ? 'pill active' : 'pill')} to="/" end>
            Command
          </NavLink>
          <NavLink className={({ isActive }) => (isActive ? 'pill active' : 'pill')} to="/shipments">
            Queue
          </NavLink>
          <NavLink className={({ isActive }) => (isActive ? 'pill active' : 'pill')} to="/dispatch">
            Dispatch
          </NavLink>
          <NavLink className={({ isActive }) => (isActive ? 'pill active' : 'pill')} to="/audit">
            Audit
          </NavLink>
          <NavLink className={({ isActive }) => (isActive ? 'pill active' : 'pill')} to="/analytics">
            Analytics &amp; ML
          </NavLink>
          <NavLink className={({ isActive }) => (isActive ? 'pill active' : 'pill')} to="/scorecard">
            Scorecard
          </NavLink>
        </nav>

        <div className="route-stage" key={location.pathname}>
          {children}
        </div>
      </main>

      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} />
    </div>
  )
}

function AuthGate() {
  const { user, loading } = useAuth()

  if (loading) {
    return (
      <div className="auth-shell">
        <div className="empty">Verifying operator session…</div>
      </div>
    )
  }

  if (!user) {
    return <LoginScreen />
  }

  return (
    <Shell>
      <Routes>
        <Route path="/" element={<Dashboard />} />
        <Route path="/shipments" element={<ShipmentsPage />} />
        <Route path="/shipments/:id" element={<ShipmentDetailPage />} />
        <Route path="/dispatch" element={<DispatchValidationPage />} />
        <Route path="/audit" element={<AuditLogPage />} />
        <Route path="/analytics" element={<AnalyticsPage />} />
        <Route path="/scorecard" element={<OutcomeScorecardPage />} />
      </Routes>
    </Shell>
  )
}

function RootRouter() {
  const location = useLocation()
  if (location.pathname.startsWith('/confirm/')) {
    return (
      <Routes>
        <Route path="/confirm/:token" element={<CustomerConfirmPage />} />
      </Routes>
    )
  }
  return (
    <AuthProvider>
      <AuthGate />
    </AuthProvider>
  )
}

export default function App() {
  return (
    <ThemeProvider>
      <ToastProvider>
        <RootRouter />
      </ToastProvider>
    </ThemeProvider>
  )
}
