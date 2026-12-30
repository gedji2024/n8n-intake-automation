-- Drops and recreates the project schema. Local demo data only.
DROP SCHEMA IF EXISTS intake CASCADE;
CREATE SCHEMA intake;

CREATE TABLE intake.service_requests (
    request_id        text PRIMARY KEY,               -- idempotency key
    payload           jsonb NOT NULL,
    payload_hash      text NOT NULL,
    status            text NOT NULL CHECK (status IN
        ('processing', 'routed', 'manual_review', 'awaiting_approval',
         'approval_rejected', 'approval_expired', 'failed')),
    category          text,
    priority          text CHECK (priority IN ('P1', 'P2', 'P3')),
    queue             text,
    rules             text[] NOT NULL DEFAULT '{}',   -- which rules fired
    requires_approval boolean,
    runs              integer NOT NULL DEFAULT 1,     -- 2+ when resumed after a failure
    execution_id      text NOT NULL,                  -- latest n8n execution
    received_at       timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);

-- The business output. UNIQUE(request_id) is the last guard against duplicates.
CREATE TABLE intake.tickets (
    ticket_id  bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id text NOT NULL UNIQUE REFERENCES intake.service_requests,
    queue      text NOT NULL,
    priority   text NOT NULL,
    sla_hours  integer,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE intake.rejected_requests (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id  text,
    payload     jsonb,
    errors      jsonb NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE intake.duplicate_events (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id  text NOT NULL,
    kind        text NOT NULL CHECK (kind IN ('duplicate', 'conflict')),
    received_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE intake.approvers (
    approver_id text PRIMARY KEY,
    role        text NOT NULL,
    active      boolean NOT NULL DEFAULT true
);

INSERT INTO intake.approvers (approver_id, role) VALUES
    ('APP-PRIVACY', 'privacy_officer'),
    ('APP-HR',      'hr_manager'),
    ('APP-FINANCE', 'finance_manager'),
    ('APP-SEC',     'security_manager'),
    ('APP-ACCOUNT', 'account_manager');

CREATE TABLE intake.approvals (
    request_id    text PRIMARY KEY REFERENCES intake.service_requests,
    status        text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'rejected', 'expired')),
    reasons       text[] NOT NULL,
    approver_role text NOT NULL,
    sla_hours     integer,
    form_url      text NOT NULL,
    requested_at  timestamptz NOT NULL DEFAULT now(),
    expires_at    timestamptz NOT NULL,
    decided_at    timestamptz,
    decided_by    text REFERENCES intake.approvers,
    comment       text
);

CREATE TABLE intake.error_log (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id   text,
    execution_id text,
    kind         text NOT NULL CHECK (kind IN
        ('api_attempt_failed', 'workflow_failed', 'approval_denied', 'approval_expired')),
    node         text,
    attempt      integer,
    http_status  integer,
    message      text,
    occurred_at  timestamptz NOT NULL DEFAULT now()
);

CREATE VIEW intake.pending_approvals AS
SELECT a.request_id, r.category, a.reasons, a.approver_role,
       a.requested_at, a.expires_at, a.form_url
FROM intake.approvals a JOIN intake.service_requests r USING (request_id)
WHERE a.status = 'pending'
ORDER BY a.requested_at;
