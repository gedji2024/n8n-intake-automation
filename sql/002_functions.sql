-- Every database write made by the workflow goes through one of these functions,
-- so each step is a single transaction and can be tested without n8n.

-- Idempotency. Returns what the caller should do with this delivery:
--   new       first time we see this id
--   resumed   same payload, earlier run failed (or died more than 10 minutes ago)
--   duplicate same payload, already handled or in progress
--   conflict  same id, different payload
CREATE FUNCTION intake.claim_request(p_id text, p_payload jsonb, p_execution text)
RETURNS TABLE (outcome text, current_status text) LANGUAGE plpgsql AS $$
DECLARE
    v_hash text := encode(sha256(convert_to(p_payload::text, 'UTF8')), 'hex');
    v_row  intake.service_requests;
BEGIN
    INSERT INTO intake.service_requests (request_id, payload, payload_hash, status, execution_id)
    VALUES (p_id, p_payload, v_hash, 'processing', p_execution)
    ON CONFLICT (request_id) DO NOTHING;
    IF FOUND THEN
        RETURN QUERY SELECT 'new', 'processing';
        RETURN;
    END IF;

    SELECT * INTO v_row FROM intake.service_requests WHERE request_id = p_id FOR UPDATE;

    IF v_row.payload_hash <> v_hash THEN
        INSERT INTO intake.duplicate_events (request_id, kind) VALUES (p_id, 'conflict');
        RETURN QUERY SELECT 'conflict', v_row.status;
    ELSIF v_row.status = 'failed'
       OR (v_row.status = 'processing' AND v_row.updated_at < now() - interval '10 minutes') THEN
        UPDATE intake.service_requests
        SET status = 'processing', runs = runs + 1, execution_id = p_execution, updated_at = now()
        WHERE request_id = p_id;
        RETURN QUERY SELECT 'resumed', 'processing';
    ELSE
        INSERT INTO intake.duplicate_events (request_id, kind) VALUES (p_id, 'duplicate');
        RETURN QUERY SELECT 'duplicate', v_row.status;
    END IF;
END $$;

CREATE FUNCTION intake.reject_request(p_id text, p_payload jsonb, p_errors jsonb)
RETURNS bigint LANGUAGE sql AS $$
    INSERT INTO intake.rejected_requests (request_id, payload, errors)
    VALUES (p_id, p_payload, p_errors) RETURNING id;
$$;

CREATE FUNCTION intake.log_error(p_id text, p_execution text, p_kind text, p_node text,
                                 p_attempt integer, p_http_status integer, p_message text)
RETURNS bigint LANGUAGE sql AS $$
    INSERT INTO intake.error_log (request_id, execution_id, kind, node, attempt, http_status, message)
    VALUES (p_id, p_execution, p_kind, p_node, p_attempt, p_http_status, left(p_message, 500))
    RETURNING id;
$$;

CREATE FUNCTION intake.fail_request(p_id text)
RETURNS text LANGUAGE sql AS $$
    UPDATE intake.service_requests SET status = 'failed', updated_at = now()
    WHERE request_id = p_id AND status = 'processing' RETURNING status;
$$;

-- Called by the error workflow, which only knows the execution id.
CREATE FUNCTION intake.record_workflow_failure(p_execution text, p_node text, p_message text)
RETURNS text LANGUAGE plpgsql AS $$
DECLARE v_id text;
BEGIN
    SELECT request_id INTO v_id FROM intake.service_requests WHERE execution_id = p_execution;
    PERFORM intake.log_error(v_id, p_execution, 'workflow_failed', p_node, NULL, NULL, p_message);
    PERFORM intake.fail_request(v_id);
    RETURN v_id;
END $$;

-- Writes the routing decision and the ticket together.
CREATE FUNCTION intake.route_request(p_id text, p_status text, p_category text, p_priority text,
                                     p_queue text, p_rules jsonb, p_sla_hours integer)
RETURNS TABLE (ticket_id bigint, status text, queue text, priority text) LANGUAGE plpgsql AS $$
#variable_conflict use_column
BEGIN
    UPDATE intake.service_requests SET
        status = p_status, category = p_category, priority = p_priority, queue = p_queue,
        rules = ARRAY(SELECT jsonb_array_elements_text(p_rules)),
        requires_approval = false, updated_at = now()
    WHERE request_id = p_id;
    INSERT INTO intake.tickets (request_id, queue, priority, sla_hours)
    VALUES (p_id, p_queue, p_priority, p_sla_hours)
    ON CONFLICT (request_id) DO NOTHING;
    RETURN QUERY SELECT t.ticket_id, p_status, t.queue, t.priority
                 FROM intake.tickets t WHERE t.request_id = p_id;
END $$;

-- Sensitive request: store the decision and wait. No ticket is created here.
CREATE FUNCTION intake.request_approval(p_id text, p_category text, p_priority text, p_queue text,
                                        p_rules jsonb, p_sla_hours integer, p_reasons jsonb,
                                        p_role text, p_form_url text, p_timeout_seconds integer)
RETURNS TABLE (status text, approver_role text, expires_at timestamptz) LANGUAGE plpgsql AS $$
#variable_conflict use_column
BEGIN
    UPDATE intake.service_requests SET
        status = 'awaiting_approval', category = p_category, priority = p_priority, queue = p_queue,
        rules = ARRAY(SELECT jsonb_array_elements_text(p_rules)),
        requires_approval = true, updated_at = now()
    WHERE request_id = p_id;
    RETURN QUERY
    INSERT INTO intake.approvals (request_id, reasons, approver_role, sla_hours, form_url, expires_at)
    VALUES (p_id, ARRAY(SELECT jsonb_array_elements_text(p_reasons)), p_role, p_sla_hours,
            p_form_url, now() + make_interval(secs => p_timeout_seconds))
    RETURNING 'awaiting_approval'::text, approver_role, expires_at;
END $$;

-- Applies a form submission, or an expiry when p_decision is NULL.
-- Only an active approver with the required role can decide. An approval and its
-- ticket are written in the same transaction.
CREATE FUNCTION intake.decide_approval(p_id text, p_decision text, p_approver text,
                                       p_comment text, p_execution text)
RETURNS TABLE (outcome text) LANGUAGE plpgsql AS $$
DECLARE v_approval intake.approvals;
BEGIN
    SELECT * INTO v_approval FROM intake.approvals WHERE request_id = p_id FOR UPDATE;
    IF v_approval.status <> 'pending' THEN
        RETURN QUERY SELECT 'already_decided';
        RETURN;
    END IF;

    IF p_decision IS NULL OR now() >= v_approval.expires_at THEN
        UPDATE intake.approvals SET status = 'expired', decided_at = now() WHERE request_id = p_id;
        UPDATE intake.service_requests SET status = 'approval_expired', updated_at = now()
        WHERE request_id = p_id;
        PERFORM intake.log_error(p_id, p_execution, 'approval_expired', 'Wait for approver',
                                 NULL, NULL, 'No valid decision before the deadline');
        RETURN QUERY SELECT 'expired';
        RETURN;
    END IF;

    IF p_decision NOT IN ('approve', 'reject') OR NOT EXISTS (
        SELECT 1 FROM intake.approvers
        WHERE approver_id = p_approver AND role = v_approval.approver_role AND active) THEN
        PERFORM intake.log_error(p_id, p_execution, 'approval_denied', 'Wait for approver', NULL, NULL,
            format('%s is not allowed to decide; role %s is required', p_approver, v_approval.approver_role));
        RETURN QUERY SELECT 'denied';
        RETURN;
    END IF;

    UPDATE intake.approvals SET
        status = CASE p_decision WHEN 'approve' THEN 'approved' ELSE 'rejected' END,
        decided_at = now(), decided_by = p_approver, comment = nullif(p_comment, '')
    WHERE request_id = p_id;

    IF p_decision = 'approve' THEN
        UPDATE intake.service_requests SET status = 'routed', updated_at = now() WHERE request_id = p_id;
        INSERT INTO intake.tickets (request_id, queue, priority, sla_hours)
        SELECT request_id, queue, priority, v_approval.sla_hours
        FROM intake.service_requests WHERE request_id = p_id
        ON CONFLICT (request_id) DO NOTHING;
        RETURN QUERY SELECT 'approved';
    ELSE
        UPDATE intake.service_requests SET status = 'approval_rejected', updated_at = now()
        WHERE request_id = p_id;
        RETURN QUERY SELECT 'rejected';
    END IF;
END $$;
