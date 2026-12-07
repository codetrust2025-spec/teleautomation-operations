import { useCallback, useEffect, useState } from 'react'
import './CompanyExpenditure.css'
import './CareerFunnel.css'

const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 2 })
const indiaTime = new Intl.DateTimeFormat('en-IN', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Kolkata' })
const sourceNames = { telegram: 'Telegram', whatsapp: 'WhatsApp', referral: 'Referral' }
const statusNames = {
  awaiting_booking: 'Awaiting booking', waitlisted: 'Waiting for slots', booked: 'Booked', consulted: 'Consulted',
  quoted: 'Quoted', partially_paid: 'Partly paid', paid: 'Paid', refunded: 'Refunded', withdrawn: 'Withdrawn',
  unqualified: 'Unqualified', lapsed: 'Lapsed', duplicate: 'Duplicate', erased: 'Erased',
}
const weekdayNames = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
export const amount = value => value == null ? '—' : currency.format(value / 100)
const rate = (part, whole) => !whole ? '—' : `${(part / whole * 100).toFixed(1)}%`

async function request(apiBase, path, payload) {
  const response = await fetch(`${apiBase}${path}`, {
    credentials: 'include',
    ...(payload !== undefined && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) }),
  })
  const result = await response.json().catch(() => ({}))
  if (!response.ok) {
    const detail = result.detail
    throw new Error(typeof detail === 'string' ? detail : detail?.message || 'Check the entered values.')
  }
  return result
}

function Leads({ apiBase, offers, busy, mutate, version }) {
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState('')
  const [needsStaff, setNeedsStaff] = useState(false)
  const [page, setPage] = useState(1)
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [selected, setSelected] = useState(null)

  useEffect(() => {
    const params = new URLSearchParams({ q: query, status, page: String(page), page_size: '25' })
    if (needsStaff) params.set('needs_staff', 'true')
    const timer = setTimeout(() => {
      request(apiBase, `/career-funnel/leads?${params}`).then(result => { setData(result); setError('') })
        .catch(err => setError(err.message))
    }, 250)
    return () => clearTimeout(timer)
  }, [apiBase, query, status, needsStaff, page, version])

  const lead = data?.leads.find(row => row.id === selected)
  return (
    <>
      <h4>Enquiries</h4>
      <div className="career-funnel-form">
        <label>Search<input className="cand-input" type="search" value={query} placeholder="Role, customer, source or ID"
          onChange={event => { setQuery(event.target.value); setPage(1) }} /></label>
        <label>Status<select className="cand-input" value={status} onChange={event => { setStatus(event.target.value); setPage(1) }}>
          <option value="">All</option>
          {Object.entries(statusNames).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select></label>
        <label className="career-funnel-check"><input type="checkbox" checked={needsStaff}
          onChange={event => { setNeedsStaff(event.target.checked); setPage(1) }} /> Needs staff follow-up</label>
      </div>
      {error && <p role="alert">{error}</p>}
      {data && (
        <>
          <div className="career-funnel-table">
            <table>
              <thead><tr>{['Received', 'Role', 'Source', 'Status', 'Paid', ''].map(label => <th key={label}>{label}</th>)}</tr></thead>
              <tbody>{data.leads.map(row => (
                <tr key={row.id} aria-selected={row.id === selected}>
                  <td>{indiaTime.format(new Date(row.consented_at))}</td>
                  <td>{row.target_role || '—'}</td><td>{sourceNames[row.source]}</td>
                  <td>{statusNames[row.status]}{row.needs_staff > 0 ? ' · needs staff' : ''}</td>
                  <td>{row.price_minor ? `${amount(row.net_paid_minor)} / ${amount(row.price_minor)}` : '—'}</td>
                  <td><button type="button" className="cand-btn" onClick={() => setSelected(row.id)}>Open</button></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          <p className="career-funnel-pager">
            <button type="button" className="cand-btn" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</button>
            <span>Page {data.page} of {data.pages} · {data.total} enquiries</span>
            <button type="button" className="cand-btn" disabled={page >= data.pages} onClick={() => setPage(page + 1)}>Next</button>
          </p>
        </>
      )}
      {lead && (
        <section className="career-funnel-lead" aria-label="Selected enquiry">
          <p><strong>{lead.target_role || 'Enquiry'}</strong> · {statusNames[lead.status]} · {lead.timeline || 'no timeline'} · {lead.id.slice(0, 8)}</p>
          {lead.contact_slot && <p>Messaging conversation {lead.contact_slot} / {lead.contact_user_id}</p>}
          {lead.status === 'consulted' && (
            Object.keys(offers).length ? (
              <form className="career-funnel-form" onSubmit={event => {
                event.preventDefault()
                const form = new FormData(event.currentTarget)
                mutate(`/career-funnel/leads/${lead.id}/quote`, { offer: form.get('offer'), customer_name: form.get('customer') })
              }}>
                <label>Customer name<input className="cand-input" name="customer" minLength={2} maxLength={80} required /></label>
                <label>Approved service<select className="cand-input" name="offer" required>
                  {Object.entries(offers).map(([code, offer]) => <option key={code} value={code}>{offer.label} · {amount(offer.price_minor)}</option>)}
                </select></label>
                <button className="cand-btn cand-btn--primary" disabled={busy}>Send quote and payment link</button>
              </form>
            ) : <p>No approved prices are configured, so no quote can be sent.</p>
          )}
          {lead.quote_id && (
            <p>
              Quote {amount(lead.price_minor)} · {lead.quote_status}
              {lead.gateway_link_url && <> · <a href={lead.gateway_link_url} target="_blank" rel="noreferrer">payment page</a></>}
              {' '}<button type="button" className="cand-btn" disabled={busy} onClick={() => mutate(`/career-funnel/quotes/${lead.quote_id}/reconcile`, {})}>Check gateway</button>
              {['open', 'link_failed'].includes(lead.quote_status) &&
                <button type="button" className="cand-btn" disabled={busy} onClick={() => mutate(`/career-funnel/quotes/${lead.quote_id}/cancel`, {})}>Cancel quote</button>}
            </p>
          )}
        </section>
      )}
    </>
  )
}

export default function CareerFunnel({ onClose, apiBase = '' }) {
  const [month, setMonth] = useState('')
  const [data, setData] = useState(null)
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)
  const [version, setVersion] = useState(0)
  const refresh = useCallback(async () => {
    setData(await request(apiBase, month ? `/career-funnel/dashboard?month=${month}-01` : '/career-funnel/dashboard'))
  }, [apiBase, month])

  useEffect(() => {
    setStatus('')
    refresh().catch(error => setStatus(error.message))
  }, [refresh])

  async function mutate(path, payload) {
    setBusy(true)
    setStatus('')
    try {
      const result = await request(apiBase, path, payload)
      await refresh()
      setVersion(value => value + 1)
      if (result.created !== undefined) setStatus(`Added ${result.created} slots; ${result.skipped} already existed; ${result.waitlist_notified} waiting candidates notified.`)
      if (result.payment_link) setStatus('Quote sent to the candidate with a payment link.')
      return true
    } catch (error) {
      setStatus(error.message)
      return false
    } finally {
      setBusy(false)
    }
  }

  const totals = data?.totals
  const capacity = data?.capacity
  const target = data?.target_minor || 0
  return (
    <div className="cand-modal-backdrop" onClick={event => event.target === event.currentTarget && onClose()}>
      <section className="compexp-modal career-funnel" role="dialog" aria-modal="true" aria-labelledby="career-funnel-title">
        <header className="compexp-header">
          <h3 id="career-funnel-title" className="compexp-title">Career service conversions</h3>
          <input className="cand-input" type="month" aria-label="Reporting month" value={month || data?.month || ''} onChange={event => setMonth(event.target.value)} />
          <button type="button" className="cand-modal-close" onClick={onClose} aria-label="Close">×</button>
        </header>
        <div className="compexp-content">
          {status && <p role="alert">{status}</p>}
          {!data && !status && <p role="status">Loading conversion data…</p>}
          {totals && (
            <>
              {!data.gateway_configured && <p role="alert">The payment gateway is not configured. Quotes cannot be sent and no revenue can be recorded.</p>}
              {!data.pricing.configured && <p role="alert">No approved prices are configured.</p>}
              <div className="career-funnel-metrics">
                {[
                  ['Enquiries today', data.new_today],
                  ['Qualified this month', `${totals.qualified} / 500`],
                  ['Paying customers', `${totals.payers} / 50`],
                  ['Qualified → paid', rate(totals.cohort_paid, totals.qualified)],
                  ['No-shows', totals.no_show],
                  ['Net collected (payment date)', amount(totals.net_collected_minor)],
                  ['Referral commission', amount(totals.referral_commission_minor)],
                  ['Company share before expenses', amount(totals.company_share_minor)],
                  ['Gateway fees', amount(totals.gateway_fees_minor)],
                  ['Settled to bank', amount(totals.settled_minor)],
                  ['Awaiting settlement (all months)', amount(totals.awaiting_settlement_minor)],
                  ['Outstanding on open quotes', `${amount(data.quotes.outstanding_minor)} · ${data.quotes.open}`],
                ].map(([label, value]) => <div key={label} className="compexp-card"><span>{label}</span><strong>{value}</strong></div>)}
              </div>
              <p>Target {amount(target)} company share before expenses: {rate(totals.company_share_minor, target)} reached.
                Money is counted on the gateway's payment date; refunds on their refund date.</p>
              {data.refunds_due.length > 0 && <p role="alert">{data.refunds_due.length} quote(s) were overpaid. Refund the excess from the gateway.</p>}
              {data.needs_staff > 0 && <p role="alert">{data.needs_staff} candidate message(s) could not be sent automatically in the last 14 days. Filter enquiries by “Needs staff follow-up”.</p>}

              <h4>Pricing and capacity</h4>
              <ul>
                {Object.entries(data.pricing.plan).map(([code, plan]) => (
                  <li key={code}>{plan.label}: {amount(plan.company_share_per_sale_minor)} per direct sale · {plan.sales_for_target} sales reach the target</li>
                ))}
                <li>Next 14 days: {capacity.free_slots_14d} free and {capacity.booked_slots_14d} booked slots for about {capacity.expected_bookings_14d} expected bookings
                  {capacity.shortfall_14d > 0 && <strong> — add {capacity.shortfall_14d} slots</strong>}</li>
                <li>{capacity.waitlisted} candidates are waiting for slots · {capacity.consultation_hours_last_30d} consultation hours at last month's demand</li>
              </ul>

              <h4>Conversion by source</h4>
              <div className="career-funnel-table">
                <table>
                  <thead><tr>{['Source', 'Enquiries', 'Qualified', 'Booked', 'Completed', 'Paid', 'Net collected', 'Company share'].map(label => <th key={label}>{label}</th>)}</tr></thead>
                  <tbody>{Object.entries(data.by_source).map(([source, row]) => (
                    <tr key={source}><th scope="row">{sourceNames[source]}</th><td>{row.enquiries}</td><td>{row.qualified}</td>
                      <td>{row.booked}</td><td>{row.completed}</td><td>{row.cohort_paid}</td>
                      <td>{amount(row.net_collected_minor)}</td><td>{amount(row.company_share_minor)}</td></tr>
                  ))}</tbody>
                </table>
              </div>

              <h4>Consultation schedule</h4>
              <form className="career-funnel-form" onSubmit={async event => {
                event.preventDefault()
                const form = event.currentTarget
                const values = new FormData(form)
                const ok = await mutate('/career-funnel/slots/schedule', {
                  host: values.get('host'), meeting_url: values.get('meeting'),
                  first_day: values.get('first'), last_day: values.get('last'),
                  weekdays: values.getAll('weekday').map(Number),
                  times: String(values.get('times')).split(',').map(value => value.trim()).filter(Boolean),
                })
                if (ok) form.reset()
              }}>
                <label>Consultant<input className="cand-input" name="host" required maxLength={80} /></label>
                <label>Meet or Zoom link<input className="cand-input" type="url" name="meeting" required /></label>
                <label>From<input className="cand-input" type="date" name="first" required /></label>
                <label>To<input className="cand-input" type="date" name="last" required /></label>
                <fieldset><legend>Days</legend>{weekdayNames.map((name, index) => (
                  <label key={name}><input type="checkbox" name="weekday" value={index} defaultChecked={index < 5} />{name}</label>
                ))}</fieldset>
                <label>Start times (IST)<input className="cand-input" name="times" required placeholder="10:00, 10:30, 11:00" /></label>
                <button className="cand-btn cand-btn--primary" disabled={busy}>Add 30-minute slots</button>
              </form>
              <ul className="career-funnel-slots">{data.slots.map(slot => (
                <li key={slot.id}>
                  <span>{indiaTime.format(new Date(slot.starts_at))} IST · {slot.host} · {slot.lead_id ? 'Booked' : 'Available'}</span>
                  {!(slot.lead_id && new Date(slot.starts_at) <= new Date()) &&
                    <button className="cand-btn" type="button" disabled={busy} onClick={() => mutate(`/career-funnel/slots/${slot.id}/cancel`, {})}>Cancel slot</button>}
                  {slot.lead_id && new Date(slot.starts_at) <= new Date() && <>
                    <button className="cand-btn" type="button" disabled={busy} onClick={() => mutate(`/career-funnel/slots/${slot.id}/complete`, {})}>Completed</button>
                    <button className="cand-btn" type="button" disabled={busy} onClick={() => mutate(`/career-funnel/slots/${slot.id}/no_show`, {})}>No-show</button>
                  </>}
                </li>
              ))}</ul>

              <Leads apiBase={apiBase} offers={data.pricing.offers} busy={busy} mutate={mutate} version={version} />
              <p>
                {data.maintenance ? `Gateway reconciliation last ran ${indiaTime.format(new Date(data.maintenance.ran_at))} IST. ` : 'Gateway reconciliation has not run yet. '}
                <button type="button" className="cand-btn" disabled={busy} onClick={() => mutate('/career-funnel/maintenance', {})}>Reconcile with gateway now</button>
              </p>
            </>
          )}
        </div>
      </section>
    </div>
  )
}
