CREATE TABLE IF NOT EXISTS research_projects (
    id TEXT PRIMARY KEY,
    goal TEXT NOT NULL,
    prior TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS research_runs (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL REFERENCES research_projects(id),
    mode TEXT NOT NULL,
    result TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_run_scope ON research_runs(project, mode, id);
CREATE TABLE IF NOT EXISTS research_hypotheses (
    id TEXT PRIMARY KEY REFERENCES research_runs(id),
    project TEXT NOT NULL REFERENCES research_projects(id),
    mode TEXT NOT NULL,
    issue TEXT NOT NULL,
    parent TEXT REFERENCES research_hypotheses(id),
    status TEXT NOT NULL,
    proposal TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_hypothesis_scope ON research_hypotheses(project, mode, issue, id);
CREATE TABLE IF NOT EXISTS research_updates (
    id INTEGER PRIMARY KEY,
    hypothesis TEXT NOT NULL REFERENCES research_hypotheses(id),
    created_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_update_hypothesis ON research_updates(hypothesis, id);
CREATE TABLE IF NOT EXISTS research_seen (
    project TEXT NOT NULL REFERENCES research_projects(id),
    mode TEXT NOT NULL,
    paper_key TEXT NOT NULL,
    first_run TEXT NOT NULL REFERENCES research_runs(id),
    last_run TEXT NOT NULL REFERENCES research_runs(id),
    PRIMARY KEY (project, mode, paper_key)
);
CREATE INDEX IF NOT EXISTS research_seen_recent ON research_seen(project, mode, last_run DESC);
CREATE TABLE IF NOT EXISTS research_findings (
    project TEXT NOT NULL REFERENCES research_projects(id),
    mode TEXT NOT NULL,
    issue TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    hypothesis TEXT NOT NULL REFERENCES research_hypotheses(id),
    detail TEXT NOT NULL,
    PRIMARY KEY(project, mode, issue, fingerprint)
);
CREATE INDEX IF NOT EXISTS research_findings_recent ON research_findings(project, mode, hypothesis DESC);
CREATE TABLE IF NOT EXISTS research_imports (
    hypothesis TEXT NOT NULL REFERENCES research_hypotheses(id),
    fingerprint TEXT NOT NULL,
    detail TEXT NOT NULL,
    PRIMARY KEY(hypothesis, fingerprint)
);

CREATE TABLE IF NOT EXISTS research_ticks (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL REFERENCES research_projects(id),
    slot INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('reserved', 'running', 'done', 'abandoned')),
    month TEXT NOT NULL,
    lease_until INTEGER NOT NULL,
    config_digest TEXT NOT NULL,
    plan TEXT NOT NULL,
    used TEXT NOT NULL,
    summary TEXT NOT NULL,
    run_id TEXT REFERENCES research_runs(id),
    UNIQUE (project, slot, attempt)
);
CREATE INDEX IF NOT EXISTS research_tick_project ON research_ticks(project, slot DESC);
CREATE TABLE IF NOT EXISTS research_resource_events (
    id INTEGER PRIMARY KEY,
    tick TEXT NOT NULL REFERENCES research_ticks(id),
    created_at INTEGER NOT NULL,
    charges TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_resource_tick ON research_resource_events(tick, id);
CREATE TABLE IF NOT EXISTS research_sessions (
    tick TEXT PRIMARY KEY REFERENCES research_ticks(id),
    identity TEXT NOT NULL,
    snapshot TEXT NOT NULL,
    resumes INTEGER NOT NULL DEFAULT 0,
    owner TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS research_effects (
    tick TEXT NOT NULL REFERENCES research_ticks(id),
    kind TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    identity TEXT NOT NULL,
    receipt TEXT,
    PRIMARY KEY (tick, kind, ordinal)
);
CREATE TABLE IF NOT EXISTS research_executed_trials (
    hypothesis TEXT PRIMARY KEY REFERENCES research_hypotheses(id),
    project TEXT NOT NULL REFERENCES research_projects(id),
    design TEXT NOT NULL,
    proof TEXT NOT NULL,
    UNIQUE(project, design)
);
