"""Hard boundaries for the formal program. None of these checks can assign a hypothesis status."""

import hashlib
import json
import sqlite3
import time
from enum import Enum
from pathlib import Path


POLICY_VERSION = "1.0.0"


class AuthorityError(ValueError):
    """Attempted action does not meet the approved policy."""


class RecoveryError(RuntimeError):
    """Stop before a second side effect when its durable state is uncertain."""


class Decision(str, Enum):
    STRATEGY = "strategy.selected"
    SCIENCE = "science.reviewed"
    TRIAL = "practice.authorized"
    COMPLETION = "execution.completed"


ACTORS = {Decision.STRATEGY: "strategy", Decision.SCIENCE: "scientific_review",
          Decision.TRIAL: "audit", Decision.COMPLETION: "execution"}


def digest(value: object) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(payload.encode()).hexdigest()


def implementation_digest(root: Path) -> str:
    paths = [*root.glob("scripts/*.py"),
             *root.glob("resources/migrations/*.sql"), root / "resources/research-methodology.toml"]
    entries = [(path.relative_to(root).as_posix(), hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest())
               for path in sorted(paths)]
    return digest(entries)


def check_dispatch(kind: str, ordinal: int, charges: dict) -> None:
    fixed = {"model": {"model_calls": 1}, "search": {"search_attempts": 1},
             "pdf": {"pdf_requests": 1}, "experiment": {"experiment_attempts": 1}}
    variable = {"model": "output_tokens", "experiment": "experiment_seconds"}
    if kind not in fixed or type(ordinal) is not int or ordinal < 1:
        raise AuthorityError("Unrecognized resource operation or ordinal")
    required = fixed[kind]
    extra = {variable[kind]} if kind in variable else set()
    if (charges.keys() != required.keys() | extra or any(charges[k] != v for k, v in required.items())
            or any(type(v) is not int or v < 1 for v in charges.values())):
        raise AuthorityError("Missing or incorrect resource charge for the requested operation")


def check_allocation(plan: dict, remaining: dict, cycle_limits: dict, pdf_maximum: int,
                     experiment_wall: int, experiments_enabled: bool) -> None:
    allowance = plan["allowance"]
    if allowance.keys() != remaining.keys() or any(
            type(value) is not int or not 0 <= value <= remaining[key] for key, value in allowance.items()):
        raise AuthorityError("Strategy exceeds the authorized resource envelope")
    attempts = allowance["experiment_attempts"]
    if (attempts not in {0, 2} or attempts and not experiments_enabled
            or allowance["experiment_seconds"] != attempts * experiment_wall):
        raise AuthorityError("Strategy exceeds the approved experiment envelope")
    if plan["phase"] == "monitor" and any(allowance.values()):
        raise AuthorityError("A monitoring cycle may not dispatch paid work")
    limits = plan["limits"]
    if (limits.keys() != cycle_limits.keys() or allowance["pdf_requests"] > pdf_maximum
            or any(type(value) is not int or not 0 <= value <= cycle_limits[key] for key, value in limits.items())
            or limits["hits"] < 1 or limits["rounds"] < 1):
        raise AuthorityError("Strategy exceeds the project's approved limits for this phase")
    for key, resource in (("queries", "search_attempts"), ("api_calls", "model_calls"), ("api_tokens", "output_tokens")):
        if plan["limits"][key] != allowance[resource]:
            raise AuthorityError("Investigation limits differ from the resource reservation")


class GovernanceLog:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def record(self, ticket: str, decision: Decision, detail: dict) -> None:
        """Called inside the same transaction as the operation it describes."""
        if not self.conn.in_transaction:
            raise RuntimeError("A governance event requires an active business transaction")
        self.conn.execute("""INSERT INTO research_governance_events(tick,kind,actor,policy_version,created_at,detail)
                             VALUES (?,?,?,?,?,?)""",
                          (ticket, decision.value, ACTORS[decision], POLICY_VERSION, int(time.time()),
                           json.dumps(detail, ensure_ascii=False, allow_nan=False)))

    def find(self, ticket: str, decision: Decision) -> dict | None:
        row = self.conn.execute("SELECT detail FROM research_governance_events WHERE tick=? AND kind=?",
                                (ticket, decision.value)).fetchone()
        return json.loads(row[0]) if row else None

    def history(self, project: str, limit: int = 64) -> list[dict]:
        rows = self.conn.execute("""SELECT e.* FROM research_governance_events e JOIN research_ticks t ON t.id=e.tick
                                    WHERE t.project=? ORDER BY e.id DESC LIMIT ?""", (project, limit))
        return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]
