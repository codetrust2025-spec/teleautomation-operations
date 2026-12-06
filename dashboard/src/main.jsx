import React from 'react'
import ReactDOM from 'react-dom/client'
import App from './App.jsx'
import { CareerConsultationPage } from './pages/CareerConsultationPage.jsx'
import { AuthGate } from './components/AuthGate.jsx'
import { SubmitSlotPage } from './pages/SubmitSlotPage.jsx'
import { ConfirmProvider } from './context/ConfirmContext.jsx'
import { AuthProvider } from './context/AuthContext.jsx'
import { AttendanceProvider } from './attendance/AttendanceContext.jsx'
import './index.css'
import './businessShell.css'
import './dailyOps.css'
import './recruitmentMail.css'
import './components/AiControlsDashboard.css'
import './components/ui/CommonModal.css'
// The shared kit loads last so its tokens and ui-* rules are the final word.
import './styles/tokens.css'
import './styles/ui.css'

const consultation = window.location.pathname.replace(/\/+$/, '') === '/career-consultation'
const submitSlot = window.location.pathname.replace(/\/+$/, '') === '/submit-slot'

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    {consultation ? <CareerConsultationPage /> : submitSlot ? <SubmitSlotPage /> : <AuthProvider><ConfirmProvider><AuthGate><AttendanceProvider><App /></AttendanceProvider></AuthGate></ConfirmProvider></AuthProvider>}
  </React.StrictMode>,
)
