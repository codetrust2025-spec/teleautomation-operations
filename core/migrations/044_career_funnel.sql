-- Career-services funnel: consented enquiries, consultations, gateway-verified
-- payments. Deliberately independent of the candidate store and the screenshot
-- payment ledger: career-service money is recorded only from the payment
-- gateway, against an approved quote, and never mixed with other service lines.

CREATE TABLE IF NOT EXISTS career_funnel_leads (
    id UUID PRIMARY KEY,
    source TEXT NOT NULL CHECK (source IN ('telegram','whatsapp','referral')),
    source_code TEXT NOT NULL,
    consent_channel TEXT CHECK (consent_channel IN ('telegram','whatsapp')),
    consent_notice_version INT NOT NULL DEFAULT 1,
    consented_at TIMESTAMPTZ NOT NULL,
    qualified_at TIMESTAMPTZ,
    target_role TEXT NOT NULL DEFAULT '',
    timeline TEXT NOT NULL DEFAULT '',
    contact_slot TEXT,
    contact_user_id BIGINT,
    withdrawn BOOLEAN NOT NULL DEFAULT FALSE,
    merged_into UUID REFERENCES career_funnel_leads(id),
    booking_open_until TIMESTAMPTZ NOT NULL,
    waitlisted_at TIMESTAMPTZ,
    erased_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (qualified_at IS NULL OR qualified_at >= consented_at),
    CHECK (merged_into IS NULL OR merged_into <> id)
);
CREATE INDEX IF NOT EXISTS career_funnel_leads_consented ON career_funnel_leads (consented_at DESC);
CREATE INDEX IF NOT EXISTS career_funnel_leads_qualified ON career_funnel_leads (qualified_at);

-- Several consultants can host the same half hour, so a slot is (time, host).
CREATE TABLE IF NOT EXISTS career_consultation_slots (
    id BIGSERIAL PRIMARY KEY,
    starts_at TIMESTAMPTZ NOT NULL,
    host TEXT NOT NULL CHECK (length(host) BETWEEN 1 AND 80),
    meeting_url TEXT NOT NULL,
    lead_id UUID REFERENCES career_funnel_leads(id),
    booked_at TIMESTAMPTZ,
    cancelled_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    no_show_at TIMESTAMPTZ,
    UNIQUE (starts_at, host),
    CHECK (completed_at IS NULL OR lead_id IS NOT NULL),
    CHECK (no_show_at IS NULL OR lead_id IS NOT NULL),
    CHECK (completed_at IS NULL OR no_show_at IS NULL)
);
-- One live booking per enquiry; a cancelled or no-show booking stays as history.
CREATE UNIQUE INDEX IF NOT EXISTS career_slots_one_live_booking
    ON career_consultation_slots (lead_id)
    WHERE lead_id IS NOT NULL AND cancelled_at IS NULL AND no_show_at IS NULL;
CREATE INDEX IF NOT EXISTS career_slots_starts ON career_consultation_slots (starts_at);

CREATE TABLE IF NOT EXISTS career_quotes (
    id UUID PRIMARY KEY,
    lead_id UUID NOT NULL REFERENCES career_funnel_leads(id),
    offer_code TEXT NOT NULL CHECK (offer_code IN ('resume_review','career_coaching','mock_interview')),
    price_minor BIGINT NOT NULL CHECK (price_minor > 0),
    referral_commission_minor BIGINT NOT NULL DEFAULT 0,
    referrer_code TEXT,
    approval_reference TEXT NOT NULL,
    customer_name TEXT NOT NULL,
    accept_partial BOOLEAN NOT NULL DEFAULT FALSE,
    status TEXT NOT NULL CHECK (status IN
        ('creating','open','partially_paid','paid','refunded','expired','cancelled','link_failed')),
    gateway_link_id TEXT UNIQUE,
    gateway_link_url TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at TIMESTAMPTZ NOT NULL,
    CHECK (referral_commission_minor BETWEEN 0 AND price_minor),
    CHECK (referral_commission_minor = 0 OR referrer_code IS NOT NULL)
);
-- 'partially_paid' is not in this index: a partial refund, or a late payment on an
-- old link, moves a quote to it while a newer quote is open, and a database refusal
-- there would lose the money record. quote() refuses a new quote while one is owed.
CREATE UNIQUE INDEX IF NOT EXISTS career_quotes_one_outstanding
    ON career_quotes (lead_id) WHERE status IN ('creating','open');

-- Rows here exist only after the gateway API itself confirmed the payment.
CREATE TABLE IF NOT EXISTS career_payments (
    payment_id TEXT PRIMARY KEY,
    quote_id UUID NOT NULL REFERENCES career_quotes(id),
    gateway TEXT NOT NULL DEFAULT 'razorpay',
    amount_minor BIGINT NOT NULL CHECK (amount_minor > 0),
    fee_minor BIGINT NOT NULL DEFAULT 0 CHECK (fee_minor >= 0),
    tax_minor BIGINT NOT NULL DEFAULT 0 CHECK (tax_minor >= 0),
    currency TEXT NOT NULL CHECK (currency = 'INR'),
    method TEXT NOT NULL DEFAULT '',
    paid_at TIMESTAMPTZ NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    settlement_id TEXT,
    settled_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS career_payments_paid_at ON career_payments (paid_at);

CREATE TABLE IF NOT EXISTS career_refunds (
    refund_id TEXT PRIMARY KEY,
    payment_id TEXT NOT NULL REFERENCES career_payments(payment_id),
    amount_minor BIGINT NOT NULL CHECK (amount_minor > 0),
    refunded_at TIMESTAMPTZ NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    settlement_id TEXT,
    settled_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS career_gateway_events (
    event_key TEXT PRIMARY KEY,
    event TEXT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    outcome TEXT NOT NULL
);

-- Candidate messages Operations asks Messaging to deliver on the consent channel.
CREATE TABLE IF NOT EXISTS career_notifications (
    id BIGSERIAL PRIMARY KEY,
    lead_id UUID NOT NULL REFERENCES career_funnel_leads(id),
    kind TEXT NOT NULL,
    dedupe_key TEXT NOT NULL UNIQUE,
    payload JSONB NOT NULL DEFAULT '{}'::jsonb,
    not_before TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    attempts INT NOT NULL DEFAULT 0,
    claim_token TEXT,
    claimed_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    outcome TEXT
);
CREATE INDEX IF NOT EXISTS career_notifications_due
    ON career_notifications (not_before) WHERE finished_at IS NULL;

CREATE TABLE IF NOT EXISTS career_funnel_runs (
    job TEXT PRIMARY KEY,
    ran_at TIMESTAMPTZ NOT NULL,
    detail JSONB NOT NULL DEFAULT '{}'::jsonb
);
