BEGIN;

ALTER TABLE workflow_runs DROP CONSTRAINT IF EXISTS ck_workflow_refinement_state;
ALTER TABLE workflow_runs ADD CONSTRAINT ck_workflow_refinement_state
    CHECK (refinement_state IN ('awaiting_feedback', 'approved', 'running', 'closed', 'reconciliation_failed'));

COMMIT;
