import { useEffect, useState } from 'react'
import './CareerConsultationPage.css'

const indianTime = new Intl.DateTimeFormat('en-IN', {
  dateStyle: 'full', timeStyle: 'short', timeZone: 'Asia/Kolkata',
})

async function update(token, action = {}, signal) {
  const response = await fetch('/public/career-consultation', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, ...action }), signal,
  })
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'This booking link is invalid.')
  return data
}

export function CareerConsultationPage() {
  const [token] = useState(() => window.location.hash.slice(1))
  const [schedule, setSchedule] = useState(null)
  const [selection, setSelection] = useState('')
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    if (!token) return
    const controller = new AbortController()
    update(token, {}, controller.signal).then(setSchedule).catch(error => {
      if (!controller.signal.aborted) setStatus(error.message)
    })
    return () => controller.abort()
  }, [token])

  async function submit(action) {
    setBusy(true)
    setStatus('')
    try {
      setSchedule(await update(token, action))
      setSelection('')
    } catch (error) {
      setStatus(error.message)
      try { setSchedule(await update(token)) } catch { /* Keep the original failure visible. */ }
    } finally {
      setBusy(false)
    }
  }

  const booking = schedule?.booking
  return (
    <main className="career-consultation-page">
      <section className="career-consultation-card">
        <h1>Free career consultation</h1>
        <p>Discuss your career goals and next steps in a 30-minute call. Times are in India Standard Time.</p>
        {!token && <p>Open the personal booking link sent in your consultation conversation.</p>}
        {token && !schedule && !status && <p role="status">Loading availability…</p>}
        {status && <p role="alert">{status}</p>}
        {booking ? (
          <>
            <h2>{booking.completed_at ? 'Consultation completed' : 'Consultation booked'}</h2>
            <p>{indianTime.format(new Date(booking.starts_at))} IST</p>
            {!booking.completed_at && <a href={booking.meeting_url} target="_blank" rel="noreferrer">Open meeting</a>}
            {!booking.completed_at && new Date(booking.starts_at) > new Date() &&
              <button type="button" className="cand-btn" disabled={busy} onClick={() => submit({ cancel: true })}>Cancel booking</button>}
          </>
        ) : schedule && (
          schedule.slots.length ? (
            <form onSubmit={event => { event.preventDefault(); submit({ starts_at: selection }) }}>
              <label htmlFor="consultation-time">Available times</label>
              <select className="cand-input" id="consultation-time" value={selection} onChange={event => setSelection(event.target.value)}>
                <option value="">Choose a time</option>
                {schedule.slots.map(time => <option key={time} value={time}>{indianTime.format(new Date(time))}</option>)}
              </select>
              <button type="submit" className="cand-btn cand-btn--primary" disabled={!selection || busy}>Book free consultation</button>
              <p>You will get a confirmation and reminders on the chat where you asked for this consultation. Reply STOP there at any time.</p>
            </form>
          ) : <p>No times are free yet. We will message you as soon as new times open, and this link will still work.</p>
        )}
      </section>
    </main>
  )
}
