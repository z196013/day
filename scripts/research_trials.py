"""Practice department's write boundary for independently recomputed synthetic proofs."""

import hashlib
import json
import sqlite3

from .research_experiments import canonical


def verified_proof(encoded: str) -> dict:
    proof = json.loads(encoded)
    if hashlib.sha256(canonical(proof["artifact"])).hexdigest() != proof["artifact_sha256"]:
        raise ValueError("Experimental artifact fingerprint differs from the stored proof")
    return proof


class TrialArchive:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    def find_design(self, project: str, design: str) -> tuple[str, dict] | None:
        row = self.conn.execute("SELECT hypothesis,proof FROM research_executed_trials WHERE project=? AND design=?",
                                (project, design)).fetchone()
        return (row["hypothesis"], verified_proof(row["proof"])) if row else None

    def get(self, project: str, hypothesis: str) -> dict | None:
        row = self.conn.execute("SELECT proof FROM research_executed_trials WHERE project=? AND hypothesis=?",
                                (project, hypothesis)).fetchone()
        return verified_proof(row["proof"]) if row else None

    def recent(self, project: str, limit: int = 12) -> list[dict]:
        rows = self.conn.execute("""SELECT hypothesis,proof FROM research_executed_trials WHERE project=?
                                    ORDER BY hypothesis DESC LIMIT ?""", (project, limit))
        return [{"hypothesis": row["hypothesis"], "proof": verified_proof(row["proof"])} for row in rows]

    def record(self, project: str, hypothesis: str, design: str, proof: dict) -> None:
        if not self.conn.in_transaction:
            raise RuntimeError("Recording proof requires the same transaction as the practice feedback")
        self.conn.execute("INSERT INTO research_executed_trials VALUES (?,?,?,?)",
                          (hypothesis, project, design, json.dumps(proof, ensure_ascii=False, allow_nan=False)))
