import { NavLink, Route, Routes } from 'react-router-dom'
import {
  Activity,
  Boxes,
  ChevronRight,
  Command,
  LayoutDashboard,
  Package,
  ShieldCheck,
} from 'lucide-react'
import Dashboard from './pages/Dashboard'
import ShipmentsPage from './pages/ShipmentsPage'
import ShipmentDetailPage from './pages/ShipmentDetailPage'
import DispatchValidationPage from './pages/DispatchValidationPage'
import AuditLogPage from './pages/AuditLogPage'

function Shell({ children }: { children: React.ReactNode }) {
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
            <small>LOGISTICS INTELLIGENCE</small>
          </div>
        </div>
        <label>WORKSPACE</label>
        <NavLink className={({ isActive }) => (isActive ? 'nav active' : 'nav')} to="/" end>
          <LayoutDashboard size={16} /> Operations command
        </NavLink>
        <NavLink className={({ isActive }) => (isActive ? 'nav active' : 'nav')} to="/shipments">
          <Package size={16} /> Shipments
        </NavLink>
        <NavLink className={({ isActive }) => (isActive ? 'nav active' : 'nav')} to="/dispatch">
          <Boxes size={16} /> Dispatch validation
        </NavLink>
        <NavLink className={({ isActive }) => (isActive ? 'nav active' : 'nav')} to="/audit">
          <ShieldCheck size={16} /> Supervisor audit
        </NavLink>
        <div className="nav muted">
          <Activity size={16} /> Analytics <i>PHASE 3+</i>
        </div>
        <div className="sidefoot">
          <span /> Synthetic demo environment
          <small>PHASE 2 · OPERATIONAL INTEGRITY</small>
        </div>
      </aside>
      <main>
        <header className="top">
          <span>
            SMARTLM <ChevronRight size={13} /> OPERATIONAL INTEGRITY
          </span>
          <b>
            <i /> DEMO ENVIRONMENT
          </b>
        </header>
        {children}
      </main>
    </div>
  )
}

export default function App() {
  return (
    <Shell>
      <Routes>
        <Route path="/" element={<Dashboard />} />
        <Route path="/shipments" element={<ShipmentsPage />} />
        <Route path="/shipments/:id" element={<ShipmentDetailPage />} />
        <Route path="/dispatch" element={<DispatchValidationPage />} />
        <Route path="/audit" element={<AuditLogPage />} />
      </Routes>
    </Shell>
  )
}
