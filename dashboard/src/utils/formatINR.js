/**
 * Rupees as the dashboard has always written them: `₹1,23,456` (Indian
 * grouping, whole rupees without decimals). One formatter, so every page
 * shows an amount the same way.
 *
 *   compact  from one lakh up, lakhs with one decimal: `₹1.5L`, `₹2L`
 *            (the Earnings breakdown's short form)
 */
export function formatINR(value, { compact = false } = {}) {
  const n = Number(value) || 0
  if (compact && Math.abs(n) >= 100000) return `₹${(n / 100000).toFixed(n % 100000 === 0 ? 0 : 1)}L`
  return `₹${n.toLocaleString('en-IN')}`
}

export default formatINR
