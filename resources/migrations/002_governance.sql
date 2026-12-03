CREATE TABLE research_governance_events (
    id INTEGER PRIMARY KEY,
    tick TEXT NOT NULL REFERENCES research_ticks(id),
    kind TEXT NOT NULL,
    actor TEXT NOT NULL,
    policy_version TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    detail TEXT NOT NULL,
    UNIQUE(tick, kind)
);
CREATE TRIGGER research_governance_no_update BEFORE UPDATE ON research_governance_events
BEGIN SELECT RAISE(ABORT, 'Governance history is append-only'); END;
CREATE TRIGGER research_governance_no_delete BEFORE DELETE ON research_governance_events
BEGIN SELECT RAISE(ABORT, 'Governance history is append-only'); END;
CREATE TRIGGER research_governance_no_replace BEFORE INSERT ON research_governance_events
WHEN EXISTS(SELECT 1 FROM research_governance_events WHERE id = NEW.id OR (tick = NEW.tick AND kind = NEW.kind))
BEGIN SELECT RAISE(ABORT, 'Governance history is append-only'); END;
