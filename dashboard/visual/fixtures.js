/**
 * Invented data for the visual harness. People, usernames and amounts are
 * made up; dates are fixed so screenshots compare day to day.
 */
const HANDLERS = [
  { account_id: 'h-1', display_name: 'Asha Rao', username: 'asha.rao', today_status: 'VERIFIED', marked_at: '2026-11-12T03:42:00Z', attended_working_days: 9, required_working_days: 10, attendance_ratio: 90, office_network_verified: true, eligibility_amount: 18000 },
  { account_id: 'h-2', display_name: 'Vikram Shetty', username: 'vikram.s', today_status: 'NOT_MARKED', marked_at: null, attended_working_days: 7, required_working_days: 10, attendance_ratio: 70, office_network_verified: null, eligibility_amount: 12000 },
  { account_id: 'h-3', display_name: 'Meera Iyer', username: 'meera.iyer', today_status: 'VERIFIED', marked_at: '2026-11-12T03:55:00Z', attended_working_days: 10, required_working_days: 10, attendance_ratio: 100, office_network_verified: true, eligibility_amount: 20000 },
  { account_id: 'h-4', display_name: 'Karan Mehta', username: 'karan.m', today_status: 'NOT_REQUIRED', today_reason: 'PUBLIC_HOLIDAY', marked_at: null, attended_working_days: 8, required_working_days: 10, attendance_ratio: 80, office_network_verified: false, eligibility_amount: null },
]

const RECORDS = [
  { attendance_date: '2026-11-12', marked_at: '2026-11-12T03:42:00Z', status: 'VERIFIED', office_network_verified: true },
  { attendance_date: '2026-11-11', marked_at: '2026-11-11T03:51:00Z', status: 'VERIFIED', office_network_verified: true },
  { attendance_date: '2026-11-10', marked_at: '2026-11-10T04:08:00Z', status: 'VERIFIED', office_network_verified: false },
]

const ELIGIBILITY = {
  attendance_ratio: 90, attended_working_days: 9, required_working_days: 10, eligibility_amount: 18000,
  period_start: '2026-11-01', period_end: '2026-11-30',
}


// AI Controls: three invented nodes, one slow and one unreachable, so every
// tone (good, warning, bad, neutral) shows up in the screenshots.
const AI_INVENTORY = [
  { id: 'node-a', label: 'Node A (GPU)', available: true, models: [{ name: 'qwen2.5:7b', size_bytes: 4.7e9 }, { name: 'llama3.1:8b', size_bytes: 4.9e9 }, { name: 'qwen3-vl:8b-instruct', size_bytes: 6.14e9 }, { name: 'nomic-embed-text', size_bytes: 2.7e8 }] },
  { id: 'node-b', label: 'Node B', available: true, models: [{ name: 'qwen2.5:7b', size_bytes: 4.7e9 }, { name: 'validator:9b', size_bytes: 5.4e9 }] },
  { id: 'node-c', label: 'Node C (spare)', available: false, models: [{ name: 'qwen2.5:7b', size_bytes: 4.7e9 }] },
]
const AI_NODES = AI_INVENTORY.map((n, i) => ({
  ...n, endpoint_reachable: i < 2, ready: i === 0, status: i < 2 ? 'online' : 'offline', primary: i === 0,
  response_time_ms: [182, 1240, null][i], loaded_models: i === 0 ? ['qwen2.5:7b'] : [],
  required_models: { 'qwen2.5:7b': true, 'validator:9b': i === 1 }, ollama_version: '0.5.7',
  breaker: { consecutive_failures: [0, 2, 9][i], in_cooldown: i === 2, cooldown_remaining_s: i === 2 ? 45 : 0 },
  gpu: i === 0 ? { size_bytes: 4.76e9, size_vram_bytes: 4.76e9 } : undefined,
}))
const AI_ROUTES = [
  [/^\/api\/ai-recruitment\/mail-model$/, { selection: { model: 'qwen2.5:7b', revision: 3, last_used: { model: 'qwen2.5:7b', node_label: 'Node A (GPU)' } }, nodes: AI_INVENTORY }],
  [/^\/api\/ai-recruitment\/ollama\/nodes$/, { primary_node: 'node-a', nodes: AI_NODES, activity: { boot: 'v', version: 1, nodes: {} } }],
  [/^\/api\/ai-recruitment\/ollama\/status$/, { models: { primary: 'qwen2.5:7b', validator: 'validator:9b', vision: 'qwen3-vl:8b-instruct', fallback: 'llama3.1:8b' }, ollama: { status: 'degraded', configured_model: 'qwen2.5:7b', successful_requests: 1284, failed_requests: 17, last_checked_at: '2026-11-12T04:58:00Z', last_successful_request_at: '2026-11-12T04:57:12Z', error_code: 'NODE_UNREACHABLE', error_message: 'Node C (spare) did not answer within 5 s.' } }],
  [/^\/api\/ai-recruitment\/ollama\/activity$/, { activity: { boot: 'v', version: 2, nodes: {} } }],
  [/^\/api\/ai-recruitment\/metrics$/, { metrics: { queue_depth: 3, ai_retry_pending_total: 0, ai_processing_failure_total: 12, mailbox_sync_success_total: 80199, mailbox_sync_failure_total: 0, websocket_connection_count: 2, ai_processing_duration_ms_avg: 5476.3 } }],
  [/^\/api\/ai-recruitment\/config$/, { enabled: true, mailbox_sync_enabled: true, interview_auto_booking_enabled: true, offer_verification_enabled: false, oauth_configured: true, gmail_pubsub_configured: true }],
  [/^\/api\/candidate-mailboxes\/health$/, { mailboxes: [{ connection_status: 'ERROR' }, { connection_status: 'CONNECTED' }, { connection_status: 'CONNECTED' }] }],
  [/^\/api\/ai-recruitment\/review$/, { events: [
    { id: 'e1', created_at: '2026-11-12T04:50:00Z', ai_model: 'qwen2.5:7b@node-a', validation_status: 'AUTO_VALIDATED', processing_duration_ms: 4210 },
    { id: 'e2', created_at: '2026-11-12T04:41:00Z', ai_model: 'qwen2.5:7b@node-b', validation_status: 'NEEDS_REVIEW', processing_duration_ms: 9870 },
    { id: 'e3', created_at: '2026-11-12T04:30:00Z', ai_model: 'qwen2.5:7b@node-a', validation_status: 'AUTO_VALIDATED', processing_duration_ms: 3990 },
    { id: 'e4', created_at: '2026-11-12T04:12:00Z', ai_model: null, validation_status: null, processing_duration_ms: null },
  ] }],
  [/^\/ai\/pure-ollama-policy$/, { enabled: true }],
  [/^\/ai\/ocr-policy$/, { enabled: false }],
  [/^\/ai\/(pure-ollama|ocr)-policy\/audit$/, { entries: [{ at: '2026-11-11T09:00:00Z', actor: 'owner', previous: false, new: true }] }],
]


// Interview Related: invented mails covering short and long subjects, long
// company names with a role, unread and opened, and the status pills.
const MAIL_SUBJECTS = [
  ['Ravi Kumar', 'Northwind Analytics', 'Senior Software Engineer - SDET', 'Next Steps for Your Job Application: Senior Software Engineer -SDET at Northwind Analytics', 'interview_shortlisted', 'Interview Shortlisted', false],
  ['Ravi Kumar', 'Contoso Systems', 'Automation Test Engineer', 'Contoso | Thank you for your application to start a career that moves you', 'interview_shortlisted', 'Interview Shortlisted', false],
  ['Ravi Kumar', 'Fabrikam Data Services Limited', 'Systems Integration Specialist', 'Thank you for applying to Fabrikam Data', 'interview_shortlisted', 'Interview Shortlisted', false],
  ['Priya Nair', 'Litware', '', 'Thanks for your interest in a career with Litware!', 'interview_shortlisted', 'Interview Shortlisted', true],
  ['Priya Nair', 'Tailspin Consultancy Services Limited', 'Salesforce QA Engineer', 'Recruitment - Profile created successfully and your application for the Salesforce QA Engineer role is now under review by the hiring team', 'interview_shortlisted', 'Interview Shortlisted', false],
  ['Arjun Mehta', 'Adventure Works Technology Private Limited', 'ServiceNow Developer', 'Invitation from an unknown sender: Interview Discussion With Arjun for ServiceNow Developer @ Thu Nov 12, 2026 5:30pm - 6:00pm (IST) (arjun.mehta@example.com)', 'interview_scheduled', 'Interview Automatically Booked', false],
  ['Arjun Mehta', 'Adventure Works Technology Private Limited', 'ServiceNow Developer', 'Invitation: Discussion With Arjun for ServiceNow @ Thu Nov 12, 2026 5:30pm - 6:00pm (IST)', 'interview_scheduled', 'Interview Automatically Booked', true],
  ['Meena Sharma', 'Woodgrove', 'Data Engineer', 'OTP for login - Woodgrove Careers', 'interview_shortlisted', 'Interview Shortlisted', true],
  ['Meena Sharma', 'Proseware', 'Senior Software Engineer', 'Verify your candidate account', 'interview_shortlisted', 'Interview Shortlisted', true],
  ['Kiran Rao', 'Wide World Importers', 'Frontend Developer', 'Interview cancelled: Frontend Developer L1', 'interview_cancelled', 'Interview Cancelled', true],
]
const MAIL_EMAILS = MAIL_SUBJECTS.map(([name, company, role, subject, classification, status, read], i) => ({
  id: `m-${i + 1}`, candidate_id: `c-${i}`, candidate_name: name, company_name: company, job_role: role,
  email_subject: subject, classification, candidate_status: status, latest_status: status, is_read: read,
  email_received_at: `2026-11-12T${String(16 - i).padStart(2, '0')}:${String(52 - i * 3).padStart(2, '0')}:00Z`,
}))
// Selection Related: one card per Candidate + Company, drawn like the approved
// iPhone mockup (16 Nov 2026) -- an unread group with no company, a Needs
// Review pair, and an opened Offer Received. Invented people and addresses.
const SELECTION_GROUPS = [
  ['c-s1', '', 'Sakthi Varadarajan', '', 8, 4, 'Needs reading', 'selection_review', ''],
  ['c-s2', 'hcltech', 'Ashwin Upadhyay', 'ashwin.upadhyay2026@example.com', 3, 0, 'Needs Review', 'selection_review', 'not stated', 'HCLTech'],
  ['c-s3', '', 'Gautham Nagaraju', 'gautham.nagaraju.it@example.com', 3, 0, 'Needs Review', 'selection_review', 'not stated'],
  ['c-s3', 'vhs', 'Gautham Nagaraju', 'gautham.nagaraju.it@example.com', 3, 0, 'Offer Received', 'offer_received', '', 'VHS Professional Services Pvt Ltd'],
].map(([id, key, name, email, total, unread, status, classification, evidence, company = null]) => ({
  candidate_id: id, company_key: key, company_name: company, candidate_name: name, candidate_email: email || null,
  total, unread, read: total - unread, category_total: total, category_unread: unread, category_read: total - unread,
  latest_status: status, latest_classification: classification, latest_status_evidence: evidence,
}))
const SELECTION_TILE_TOTALS = { unread: 4, opened: 37, retry: 0, booking: 0, all: 41 }
const MAIL_ROUTES = [
  [/^\/api\/mail-monitoring\/emails$/, { emails: MAIL_EMAILS, total: 210, companies: [] }],
  [/^\/api\/mail-monitoring\/groups$/, { groups: SELECTION_GROUPS, total: 11, companies: [{ key: 'hcltech', name: 'HCLTech' }, { key: 'vhs', name: 'VHS Professional Services Pvt Ltd' }] }],
  [/^\/api\/mail-monitoring\/notifications$/, ({ url }) => {
    const q = url.searchParams
    if (q.get('classification_group') !== 'selection') return { notifications: [], total: 17 }
    const tile = q.get('is_read') === 'false' ? 'unread' : q.get('is_read') === 'true' ? 'opened'
      : q.get('priority') === 'retry_pending' ? 'retry' : q.get('priority') === 'booking_failed' ? 'booking' : 'all'
    return { notifications: [], total: SELECTION_TILE_TOTALS[tile] }
  }],
  [/^\/api\/mail-monitoring\/summary$/, { summary: { unread: 17 } }],
]

// Bookings Analytics (and the Daily Ops counters): interview rows answered the
// way /candidates/interviews/global and /monitor answer -- range, technology
// and level, then the candidate -- so every figure comes through the "API".
const BA_STATUS = ['attended', 'not_attended', 'technical_issue', 'cancelled', 'rescheduled', 'released_for_reschedule', 're_service']
const BA_PEOPLE = [
  ['Asha Rao', 9, 'React JS'], ['Ravi Kumar', 8, 'ServiceNow'], ['Meera Iyer', 7, 'React JS'],
  ['Kiran Shah', 6, 'Power BI'], ['Divya Menon', 5, 'Python'], ['Arjun Nair', 5, 'ServiceNow'],
  ['Lata Pillai', 4, 'Java Full Stack'], ['Gopal Reddy', 4, 'Salesforce'], ['Hema Joshi', 3, 'React JS'],
  ['Imran Khan', 3, 'Azure DevOps'], ['Jaya Das', 2, 'Power BI'], ['Kavya Bhat', 2, 'Python'], ['Zubin Mistry', 1, 'ETL'],
]
const BA_LEVELS = ['L1', 'L1', 'L2', 'Screening', '', 'Final', 'HR']
const BA_OUTCOMES = ['attended', 'attended', 'attended', 'cancelled', '', 'rescheduled', 'not_attended', 'technical_issue', 'attended', 're_service']
const BA_ROWS = (() => {
  const rows = []
  let n = 0
  for (const [name, count, technology] of BA_PEOPLE) {
    for (let i = 0; i < count; i += 1) {
      n += 1
      rows.push({
        id: `b${n}`, name, technology, technology_resolved: technology,
        stage: name === 'Meera Iyer' ? 'completed' : 'in_progress', service_type: 'profile_service', candidate_selected: name === 'Meera Iyer',
        interview_round: BA_LEVELS[n % BA_LEVELS.length],
        interview_attendance_status: BA_OUTCOMES[n % BA_OUTCOMES.length], interview_attendance_status_resolved: BA_OUTCOMES[n % BA_OUTCOMES.length],
        interview_attendee: n % 2 ? 'Bhavana' : 'Nikhila', interview_company: ['Altimetrik', 'Infocepts', 'Mphasis', 'Zensar', 'Hexaware'][n % 5],
        date: `2026-${String((n % 6) + 5).padStart(2, '0')}-${String((n % 27) + 1).padStart(2, '0')}`, time: '15:00', time_end: '16:00',
      })
    }
  }
  // Upcoming phone-card cases (29 Nov): a long company, an AI booking with no
  // company and no round, so the card layout is checked against real shapes.
  const day = offset => { const d = new Date(); d.setDate(d.getDate() + offset); return d.toISOString().slice(0, 10) }
  const shot = 'data:image/svg+xml;utf8,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="320" height="180"><rect width="320" height="180" fill="#333"/></svg>')
  rows.push(
    { id: 'u1', name: 'Pujitha', phone: '9652603125', technology: 'React JS', interview_round: 'L1', interview_company: 'Bluerose technologies', interview_attendee: 'Bhavana', interview_booking_source: 'candidate_booked', date: day(1), time: '16:00', time_end: '16:30', slot_screenshot_proof: shot },
    { id: 'u2', name: 'Pujitha', phone: '9652603125', technology: 'React JS', interview_round: 'L1', interview_company: '3SC', interview_attendee: 'Bhavana', interview_booking_source: 'candidate_booked', date: day(1), time: '17:00', time_end: '18:00', slot_screenshot_proof: shot },
    { id: 'u3', name: 'Sakthivel Thangaraj', phone: '8220602935', technology: 'GoogleCloudPlatform', interview_round: '', interview_company: '', interview_attendee: 'Bhavana', interview_booking_source: 'ai_auto_booked', date: day(2), time: '20:00', time_end: '20:30', slot_screenshot_proof: shot },
  )
  return rows
})()
function baSelect(url) {
  const p = url.searchParams
  let rows = BA_ROWS.filter(row => (!p.get('from') || row.date >= p.get('from')) && (!p.get('to') || row.date <= p.get('to')))
  if (p.get('technology')) rows = rows.filter(row => row.technology === p.get('technology'))
  if (p.get('round')) rows = rows.filter(row => (row.interview_round || 'Unspecified') === p.get('round'))
  const optionRows = rows
  if (p.get('candidate')) rows = rows.filter(row => row.name === p.get('candidate'))
  return { rows, optionRows }
}
const baBuckets = map => [...map.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([name, count]) => ({ name, count }))
function baSummary({ url }) {
  const { rows, optionRows } = baSelect(url)
  const selected = new Set(BA_ROWS.filter(row => row.candidate_selected).map(row => row.name))
  const tally = (key, map) => map.set(key, (map.get(key) || 0) + 1)
  const counts = new Map(); const levels = new Map(); const techs = new Map(); const people = new Map(); const byCandidate = new Map()
  for (const row of optionRows) {
    const entry = byCandidate.get(row.name) || { name: row.name, scheduled: 0, pending: 0, ...Object.fromEntries(BA_STATUS.map(k => [k, 0])) }
    entry.scheduled += 1
    entry[row.interview_attendance_status || 'pending'] += 1
    byCandidate.set(row.name, entry)
  }
  for (const row of rows) {
    tally(row.interview_attendance_status || 'pending', counts)
    tally(row.interview_round || 'Unspecified', levels)
    tally(row.technology, techs)
    tally(row.name, people)
  }
  return {
    status: 'ok',
    booking_overview: { total: rows.length, by_candidate: baBuckets(people).map(e => ({ ...e, selected: selected.has(e.name) })), by_level: baBuckets(levels), by_technology: baBuckets(techs) },
    interviews: {
      count: rows.length, pending_count: counts.get('pending') || 0,
      ...Object.fromEntries(BA_STATUS.map(k => [`${k}_count`, counts.get(k) || 0])),
      by_candidate: [...byCandidate.values()].map(e => ({ ...e, selected: selected.has(e.name) })).sort((a, b) => b.scheduled - a.scheduled || a.name.localeCompare(b.name)),
    },
    available_months: [],
  }
}
// One candidate for the Edit candidate dialog (29 Nov): round-wise, external,
// a custom technology and one verified payment proof.
const EDIT_CANDIDATE = {
  id: 'cand-edit-1', name: 'Tummala Sankara Sai', stage: 'in_progress', technology: 'Associate Engineer - Mainframe',
  phone: '7036580775', email: '', reference: 'Ravinder', date: '2026-11-24', service_type: 'round_wise',
  interview_scope: 'external', consultancy: false, expected: 5000, payment_received: 6000, payment_is_proof_derived: true,
  expected_minimum: 5000, verified_received: 6000, above_minimum: 1000, balance_due: 0, verified_proof_count: 1,
  payment_proofs: [{ id: 'pp1', amount: 6000, status: 'verified', utr: '452615964148', uploaded_at: '2026-11-22T13:41:00Z', note: 'Verified payment proof · submit-slot' }],
}
const BA_ROUTES = [
  [/^\/candidates$/, { status: 'ok', candidates: [EDIT_CANDIDATE], total: 1 }],
  [/^\/candidates\/stats$/, { status: 'ok', total: 1 }],
  [/^\/candidates\/interviews\/global$/, baSummary],
  [/^\/candidates\/interviews\/monitor$/, ({ url }) => { const { rows } = baSelect(url); return { status: 'ok', interviews: rows, count: rows.length } }],
]

export const routes = [
  ...MAIL_ROUTES,
  ...AI_ROUTES,
  ...BA_ROUTES,
  [/^\/auth\/status$/, ({ role }) => ({
    enabled: true, authenticated: true, username: role === 'admin' ? 'owner' : 'asha.rao', role,
    display_name: role === 'admin' ? 'Owner' : 'Asha Rao', account_id: role === 'admin' ? 'a-1' : 'h-1',
  })],
  [/^\/attendance\/status$/, {
    profile: { display_name: 'Asha Rao' }, eligibility: ELIGIBILITY, records: RECORDS,
    popup: { attendance_date: '2026-11-12', marked: true, show: false },
  }],
  [/^\/attendance\/checkout$/, {
    date: '2026-11-12', can_check_out: false, checked_out: false, window_opens_at: '6:30 PM',
    blockers: [
      { kind: 'INTERVIEW_OUTCOME_PENDING', summary: 'Interviews still need an outcome', count: 2, items: [
        { name: 'Ravi Kumar', company: 'Altimetrik', time: '11:00 AM' },
        { name: 'Neha Joshi', company: 'Infocepts', time: '3:30 PM' },
      ] },
      { kind: 'DAILY_TASKS_PENDING', summary: 'Pending works are open', count: 1, items: [{ label: 'Upload payment proof' }] },
    ],
  }],
  [/^\/attendance\/holidays$/, { holidays: [
    { holiday_date: '2026-11-14', name: 'Children’s Day (office closed)', active: true },
    { holiday_date: '2026-11-01', name: 'Karnataka Rajyotsava', active: true },
  ] }],
  [/^\/attendance\/salary-recommendations$/, { recommendations: [
    { id: 'r-1', display_name: 'Vikram Shetty', previous_eligibility_amount: 15000, recommended_eligibility_amount: 12000, attended_working_days: 7, required_working_days: 10, attendance_ratio: 70 },
  ] }],
  [/^\/attendance\/admin\/users$/, {
    users: HANDLERS.map(h => ({ account_id: h.account_id, name: h.display_name, username: h.username, role: 'handler', active: true, password_configured: true, last_login: '2026-11-12T04:10:00Z', account_source: 'operations' })),
    findings: { duplicate_identity_groups: [], inactive_usernames: [], orphaned_usernames: [], multiple_auth_source_usernames: [] },
  }],
  [/^\/attendance\/admin\/overview$/, { users: HANDLERS, period_start: '2026-11-01', period_end: '2026-11-30' }],
  [/^\/attendance\/admin\/shutdowns$/, { global: { active: false }, handlers: { 'h-4': { active: true, handler_active: true, scope: 'HANDLER' } }, audit_events: [{ action: 'SHUTDOWN', scope: 'HANDLER' }] }],
  [/^\/attendance\/admin\/history$/, { profile: { display_name: 'Asha Rao' }, eligibility: ELIGIBILITY, records: RECORDS }],
]
