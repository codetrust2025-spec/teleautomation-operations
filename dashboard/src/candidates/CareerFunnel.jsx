import { useCallback, useEffect, useState } from 'react'
import './CompanyExpenditure.css'
import './CareerFunnel.css'

const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 })
const indiaTime = new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata' })
const sourceNames = { telegram: 'Telegram', whatsapp: 'WhatsApp', referral: 'Referral' }
const amount = value => value == null ? 'Unavailable' : currency.format(value / 100)
const rate = (paid, qualified) => paid == null || !qualified ? '—' : `${(paid / qualified * 100).toFixed(1)}%`

async function request(apiBase, path, payload) {
  const upload = payload instanceof FormData
  const response = await fetch(`${apiBase}${path}`, {
    credentials: 'include',
    ...(payload && { method: 'POST', headers: upload ? undefined : { 'Content-Type': 'application/json' }, body: upload ? payload : JSON.stringify(payload) }),
  })
  const result = await response.json()
  if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Check the entered values.')
  return result
}

export default function CareerFunnel({ onClose, apiBase = '' }) {
  const [month, setMonth] = useState('')
  const [data, setData] = useState(null)
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  const [selected, setSelected] = useState('')
  const refresh = useCallback(async () => {
    const result = await request(apiBase, month ? `/career-funnel/dashboard?month=${month}-01` : '/career-funnel/dashboard')
    setData(result)
  }, [apiBase, month])

  useEffect(() => {
    setStatus('')
    setData(null)
    refresh().catch(error => setStatus(error.message))
  }, [refresh])

  async function mutate(path, payload) {
    setBusy(true)
    setStatus('')
    try {
      const result = await request(apiBase, path, payload)
      await refresh()
      if (result.payment_status === 'needs_review') setStatus('The receipt requires payment review. It has not been included in revenue.')
      return true
    } catch (error) {
      setStatus(error.message)
      return false
    } finally {
      setBusy(false)
    }
  }

  const totals = data?.totals
  const lead = data?.leads.find(row => row.id === selected)
  const period = data?.month || month
  return (
    <div className="cand-modal-backdrop" onClick={event => event.target === event.currentTarget && onClose()}>
      <section className="compexp-modal career-funnel" role="dialog" aria-modal="true" aria-labelledby="career-funnel-title">
        <header className="compexp-header">
          <h3 id="career-funnel-title" className="compexp-title">Career service conversions</h3>
          <input className="cand-input" type="month" aria-label="Reporting month" value={month || period || ''} onChange={event => setMonth(event.target.value)} />
          <button type="button" className="cand-modal-close" onClick={onClose} aria-label="Close">×</button>
        </header>
        <div className="compexp-content">
          {status && <p role="alert">{status}</p>}
          {!data && !status && <p role="status">Loading conversion data…</p>}
          {totals && (
            <>
              <div className="career-funnel-metrics">
                {[
                  ['Enquiries today', data.new_today], ['Qualified this month', `${totals.qualified} / 500`],
                  ['Paying candidates', totals.payers == null ? 'Unavailable' : `${totals.payers} / 50`],
                  ['Qualified cohort conversion', rate(totals.cohort_paid, totals.qualified)],
                  ['Share of verified collections', totals.gross_minor > 0 ? rate(totals.company_share_minor, totals.gross_minor) : '—'],
                  ['Pending quotes', totals.pending ?? 'Unavailable'],
                  ['Company share before expenses', amount(totals.company_share_minor)],
                  ['Approved share on reconciled receipts', amount(totals.approved_share_minor)],
                  ['Company share per payer', totals.payers ? amount(totals.company_share_minor / totals.payers) : '—'],
                ].map(([label, value]) => <div key={label} className="compexp-card"><span>{label}</span><strong>{value}</strong></div>)}
              </div>
              <p>Monthly company share target ₹5,00,000. Qualification cohorts can convert in a later month. Pending quotes are current across months.</p>
              {!data.ledger_available && <p role="status">Verified-payment figures are unavailable until the ledger reconciles.</p>}
              <h4>Conversion by source</h4>
              <div className="career-funnel-table">
                <table>
                  <thead><tr>{['Source', 'Enquiries', 'Qualified', 'Booked', 'Completed', 'Cohort conversion', 'Monthly share'].map(label => <th key={label}>{label}</th>)}</tr></thead>
                  <tbody>{Object.entries(data.by_source).sort(([, a], [, b]) => (b.company_share_minor ?? 0) - (a.company_share_minor ?? 0)).map(([source, row]) => (
                    <tr key={source}><th scope="row">{sourceNames[source]}</th><td>{row.enquiries}</td><td>{row.qualified}</td>
                      <td>{row.booked}</td><td>{row.completed}</td><td>{rate(row.cohort_paid, row.qualified)}</td><td>{amount(row.company_share_minor)}</td></tr>
                  ))}</tbody>
                </table>
              </div>

              <h4>Consultation schedule</h4>
              <form className="career-funnel-form" onSubmit={async event => {
                event.preventDefault()
                const form = event.currentTarget
                const values = new FormData(form)
                if (await mutate('/career-funnel/slots', { starts_at: `${values.get('starts')}+05:30`, meeting_url: values.get('meeting') })) form.reset()
              }}>
                <label>Start in IST<input className="cand-input" type="datetime-local" name="starts" step="1800" required /></label>
                <label>Meeting URL<input className="cand-input" type="url" name="meeting" required /></label>
                <button className="cand-btn cand-btn--primary" disabled={busy}>Add 30-minute slot</button>
              </form>
              <ul className="career-funnel-slots">{data.slots.map(slot => (
                <li key={slot.starts_at}>
                  <span>{indiaTime.format(new Date(slot.starts_at))} IST · {slot.lead_id ? 'Booked' : 'Available'}</span>
                  <button className="cand-btn" type="button" disabled={busy} onClick={() => mutate('/career-funnel/slots/cancel', { starts_at: slot.starts_at })}>Cancel slot</button>
                  {slot.lead_id && new Date(slot.starts_at) <= new Date() && <button className="cand-btn" type="button" disabled={busy} onClick={() => mutate('/career-funnel/slots/complete', { starts_at: slot.starts_at })}>Mark completed</button>}
                </li>
              ))}</ul>

              <h4>Enquiry and payment reconciliation</h4>
              <label>Select an enquiry
                <select className="cand-input" value={selected} onChange={event => setSelected(event.target.value)}>
                  <option value="">Choose an enquiry</option>
                  {data.leads.map(row => <option key={row.id} value={row.id}>{row.target_role || 'New enquiry'} · {sourceNames[row.source]} · {row.id.slice(0, 8)}</option>)}
                </select>
              </label>
              {lead && <p>{lead.withdrawn ? 'Contact withdrawn' : lead.completed_at ? 'Consultation complete' : lead.starts_at ? 'Consultation booked' : 'Awaiting booking'} · {lead.payment_status}</p>}
              {lead?.completed_at && !lead.withdrawn && !lead.candidate_id && (
                Object.keys(data.offers).length ? (
                  <form className="career-funnel-form" onSubmit={event => {
                    event.preventDefault()
                    const form = new FormData(event.currentTarget)
                    mutate(`/career-funnel/leads/${lead.id}/quote`, { candidate_id: form.get('candidate'), offer: form.get('offer') })
                  }}>
                    <label>Operations candidate ID<input className="cand-input" name="candidate" required /></label>
                    <label>Approved offer<select className="cand-input" name="offer" required>{Object.entries(data.offers).map(([code, offer]) => <option key={code} value={code}>{offer.label} · {amount(offer.price_minor)}</option>)}</select></label>
                    <button className="cand-btn" disabled={busy}>Record approved quote</button>
                  </form>
                ) : <p>No approved prices are configured.</p>
              )}
              {lead?.contact_slot && <p>Messaging conversation {lead.contact_slot} / {lead.contact_user_id}</p>}
              {lead?.candidate_id && lead.payment_status !== 'verified' && (
                <form className="career-funnel-form" onSubmit={event => {
                  event.preventDefault()
                  mutate(`/career-funnel/leads/${lead.id}/verify-receipt`, new FormData(event.currentTarget))
                }}>
                  <label>Payment receipt<input className="cand-input" type="file" name="file" accept="image/*" required /></label>
                  <button className="cand-btn cand-btn--primary" disabled={busy}>Verify receipt</button>
                </form>
              )}
              {lead?.candidate_id && lead.payment_status !== 'verified' && (
                <form className="career-funnel-form" onSubmit={event => {
                  event.preventDefault()
                  const form = new FormData(event.currentTarget)
                  mutate(`/career-funnel/leads/${lead.id}/receipt`, { ledger_entry_id: form.get('receipt').trim() })
                }}>
                  <span>Quote {amount(lead.price_minor)} · approval {lead.approval_reference}</span>
                  <label>Verified ledger receipt ID<input className="cand-input" name="receipt" pattern="le_[0-9a-f]{16}" required /></label>
                  <button className="cand-btn" disabled={busy}>Reconcile payment</button>
                </form>
              )}
            </>
          )}
        </div>
      </section>
    </div>
  )
}
