import React from 'react'
import ReactDOM from 'react-dom/client'
import './index.css'
import './businessShell.css'
import './dailyOps.css'
import './recruitmentMail.css'
import './components/AiControlsDashboard.css'
import './components/ui/CommonModal.css'
// The shared kit loads last so its tokens and ui-* rules are the final word.
import './styles/tokens.css'
import './styles/ui.css'
// Phones only (max-width: 767px): the approved mobile design, 11 Dec 2026.
import './styles/mobile.css'

const consultation = window.location.pathname.replace(/\/+$/, '') === '/career-consultation'
const submitSlot = window.location.pathname.replace(/\/+$/, '') === '/submit-slot'
const Entry = consultation
  ? React.lazy(() => import('./pages/CareerConsultationPage.jsx').then(module => ({ default: module.CareerConsultationPage })))
  : submitSlot
  ? React.lazy(() => import('./pages/SubmitSlotPage.jsx').then(module => ({ default: module.SubmitSlotPage })))
  : React.lazy(() => import('./DashboardEntry.jsx'))

ReactDOM.createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <React.Suspense fallback={<p role="status">Loading Operations…</p>}>
      <Entry />
    </React.Suspense>
  </React.StrictMode>,
)
