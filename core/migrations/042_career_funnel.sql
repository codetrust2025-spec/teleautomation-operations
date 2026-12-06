CREATE TABLE IF NOT EXISTS career_funnel_leads (
    id UUID PRIMARY KEY,
    source TEXT NOT NULL CHECK (source IN ('telegram','whatsapp','referral')),
    source_code TEXT NOT NULL,
    consented_at TIMESTAMPTZ NOT NULL,
    qualified_at TIMESTAMPTZ,
    target_role TEXT NOT NULL DEFAULT '',
    contact_slot TEXT,
    contact_user_id BIGINT,
    withdrawn BOOLEAN NOT NULL DEFAULT FALSE,
    candidate_id TEXT UNIQUE,
    offer_code TEXT,
    price_minor BIGINT,
    expected_company_share_minor BIGINT,
    approval_reference TEXT,
    quoted_at TIMESTAMPTZ,
    CHECK (qualified_at IS NULL OR qualified_at >= consented_at)
);

CREATE TABLE IF NOT EXISTS career_consultation_slots (
    starts_at TIMESTAMPTZ PRIMARY KEY,
    meeting_url TEXT NOT NULL,
    cancelled BOOLEAN NOT NULL DEFAULT FALSE,
    lead_id UUID UNIQUE REFERENCES career_funnel_leads(id),
    booked_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    CHECK (completed_at IS NULL OR lead_id IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS career_funnel_receipts (
    ledger_entry_id TEXT PRIMARY KEY,
    payment_id TEXT NOT NULL UNIQUE,
    lead_id UUID NOT NULL REFERENCES career_funnel_leads(id),
    linked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
