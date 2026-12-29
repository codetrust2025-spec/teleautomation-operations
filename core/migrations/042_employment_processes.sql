-- Employment processes (7 Dec 2026): Mail Alerts groups a candidate's
-- companies into one hiring process -- payroll employer, client, recruitment
-- agency, background-check vendor -- from evidence the mail carries
-- (core/employment_process.py). The grouping is read from the alerts as they
-- are; nothing here rewrites an alert, a company name or a classification.
--
-- Additive only.

-- A person's answer in AI Mail Review to "is this company part of that
-- process?". The latest answer for a pair of companies decides; earlier
-- answers stay as the history of the decision.
CREATE TABLE IF NOT EXISTS employment_relationship_decisions (
    id TEXT PRIMARY KEY,
    person_id TEXT NOT NULL,
    member_key TEXT NOT NULL,
    other_key TEXT NOT NULL,
    decision TEXT NOT NULL CHECK (decision IN ('merge', 'separate')),
    note TEXT,
    evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
    decided_by TEXT NOT NULL,
    decided_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS employment_relationship_decisions_person
    ON employment_relationship_decisions (person_id, decided_at);

-- The ledger: which process each company of a merged process, or of an
-- unverified association, was last recorded in, with the evidence. Every
-- change to it is written to recruitment_audit_log, so the history of how
-- the grouping changed (a new mail joining two companies, a review) is kept.
CREATE TABLE IF NOT EXISTS employment_process_members (
    person_id TEXT NOT NULL,
    member_key TEXT NOT NULL,
    process_key TEXT NOT NULL,
    member_name TEXT,
    role TEXT NOT NULL,
    relation TEXT NOT NULL CHECK (relation IN ('member', 'unverified')),
    evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
    alert_count INTEGER NOT NULL DEFAULT 0,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (person_id, member_key)
);
