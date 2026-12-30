import React, { useEffect, useState } from 'react'
import './CompanyUpi.css'

export default function CompanyUpi({ api }) {
  const [pay, setPay] = useState(null)
  const [notice, setNotice] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    fetch(api + '/public/slots/company-upi', { cache: 'no-store', signal: controller.signal })
      .then(res => res.ok ? res.json() : null)
      .then(p => {
        if (!controller.signal.aborted && p?.uri?.startsWith('upi://pay?pa=' + p.id + '&') &&
            p.qr?.startsWith('data:image/png;base64,') && p.name) setPay(p)
      }).catch(() => {})
    return () => controller.abort()
  }, [api])
  if (!pay) return null
  async function copy() {
    try {
      await navigator.clipboard.writeText(pay.id)
      setNotice('UPI ID copied')
    } catch {
      setNotice('Select the UPI ID above to copy it manually.')
    }
  }
  return (
    <details className="company-upi">
      <summary>Pay by UPI</summary>
      <div>
        <img width="188" height="188" src={pay.qr} alt={'UPI payment QR for ' + pay.name} />
        <section>
          <strong>{pay.name}</strong>
          <span>{pay.id}</span>
          <div className="company-upi-actions">
            <a href={pay.uri}>Open UPI app</a>
            <button type="button" onClick={copy}>Copy UPI ID</button>
          </div>
          <small role="status">{notice}</small>
          <p>Check the name and enter only the agreed outstanding amount. Already paid? Upload your receipt below.</p>
        </section>
      </div>
    </details>
  )
}
