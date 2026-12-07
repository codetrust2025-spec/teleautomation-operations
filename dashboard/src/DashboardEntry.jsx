import React from 'react'
import App from './App.jsx'
import { AuthGate } from './components/AuthGate.jsx'
import { ConfirmProvider } from './context/ConfirmContext.jsx'
import { AuthProvider } from './context/AuthContext.jsx'
import { AttendanceProvider } from './attendance/AttendanceContext.jsx'

export default function DashboardEntry() {
  return (
    <AuthProvider>
      <ConfirmProvider>
        <AuthGate>
          <AttendanceProvider><App /></AttendanceProvider>
        </AuthGate>
      </ConfirmProvider>
    </AuthProvider>
  )
}
