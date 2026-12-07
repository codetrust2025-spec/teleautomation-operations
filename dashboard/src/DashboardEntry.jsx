import React from 'react'
import { AuthGate } from './components/AuthGate.jsx'
import { ConfirmProvider } from './context/ConfirmContext.jsx'
import { AuthProvider } from './context/AuthContext.jsx'
import { AttendanceProvider } from './attendance/AttendanceContext.jsx'

const App = React.lazy(() => import('./App.jsx'))

export default function DashboardEntry() {
  return (
    <AuthProvider>
      <ConfirmProvider>
        <AuthGate>
          <AttendanceProvider>
            <React.Suspense fallback={<p role="status">Loading dashboard…</p>}><App /></React.Suspense>
          </AttendanceProvider>
        </AuthGate>
      </ConfirmProvider>
    </AuthProvider>
  )
}
