-- Candidate designation and technology-stack classification (Dec 2026).
--
-- A candidate's technical designation, primary technology stack and
-- secondary skills, with how sure we are of them: verified (checked against
-- the resume), provisional (read from the technology field or a resume file
-- name) or verification_required. Designation and stack ids come from
-- features/designation_taxonomy.json.
--
-- Kept beside candidates_store, never inside it: a classification change
-- cannot touch a booking, a payment, an earning, the interview history or the
-- candidate's own technology value, which stays exactly as it was entered.
-- One row per candidate record id; duplicate records of one person are left
-- as they are and each carries its own row.
--
-- Additive only. Rolling back the code leaves these tables unread.
CREATE TABLE IF NOT EXISTS candidate_classifications (
    candidate_id TEXT PRIMARY KEY,
    designation_id TEXT NOT NULL,
    stack_id TEXT NOT NULL DEFAULT '',
    secondary_skills JSONB NOT NULL DEFAULT '[]'::jsonb,
    status TEXT NOT NULL CHECK (status IN ('verified', 'provisional', 'verification_required')),
    -- 'experience': the role the resume shows. 'target': the role the
    -- candidate is aiming for, which no resume can verify.
    basis TEXT NOT NULL DEFAULT 'experience' CHECK (basis IN ('experience', 'target')),
    CHECK (basis = 'experience' OR status <> 'verified'),
    evidence JSONB NOT NULL DEFAULT '{}'::jsonb,
    -- The technology field as it read when this classification was recorded,
    -- so a later edit to it can be flagged for review.
    source_technology TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    updated_by TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    verified_by TEXT,
    verified_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS candidate_classifications_status
    ON candidate_classifications (status);

-- Every change, append-only: what it was, what it became, who and when.
CREATE TABLE IF NOT EXISTS candidate_classification_history (
    id BIGSERIAL PRIMARY KEY,
    candidate_id TEXT NOT NULL,
    action TEXT NOT NULL,
    before JSONB,
    after JSONB NOT NULL,
    changed_by TEXT NOT NULL,
    changed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS candidate_classification_history_candidate
    ON candidate_classification_history (candidate_id, changed_at);

CREATE OR REPLACE FUNCTION reject_classification_history_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION 'Candidate classification history is append-only'
    USING ERRCODE = '55000';
END;
$$;
DROP TRIGGER IF EXISTS candidate_classification_history_immutable ON candidate_classification_history;
CREATE TRIGGER candidate_classification_history_immutable
  BEFORE UPDATE OR DELETE ON candidate_classification_history
  FOR EACH ROW EXECUTE FUNCTION reject_classification_history_mutation();
DROP TRIGGER IF EXISTS candidate_classification_history_no_truncate ON candidate_classification_history;
CREATE TRIGGER candidate_classification_history_no_truncate
  BEFORE TRUNCATE ON candidate_classification_history
  FOR EACH STATEMENT EXECUTE FUNCTION reject_classification_history_mutation();
