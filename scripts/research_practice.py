"""Import integrity-checked observations into the existing practice-feedback loop."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from pathlib import Path

from .research_memory import ResearchStore, dump


def read_bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as handle:
        value = handle.read(limit + 1)
    if len(value) > limit:
        raise ValueError("An observation file exceeds its size limit")
    return value


def number(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError("The data do not contain a numeric observation")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("The observed value must be finite")
    return result


def metric_value(source: dict, contents: bytes) -> tuple[float, int | None]:
    if source.get("type") == "json_number":
        value = json.loads(contents)
        pointer = source.get("path")
        if not isinstance(pointer, list) or not 1 <= len(pointer) <= 10:
            raise ValueError("Give a JSON path to the recorded metric")
        try:
            for part in pointer:
                if isinstance(value, dict) and isinstance(part, str) or (
                    isinstance(value, list) and type(part) is int and 0 <= part < len(value)
                ):
                    value = value[part]
                else:
                    raise ValueError("Invalid JSON path component for the recorded metric")
        except KeyError:
            raise ValueError("The metric path is absent from the observation") from None
        return number(value), None
    if source.get("type") == "paired_mean":
        fields = [source.get(key) for key in ("unit", "control", "intervention")]
        if not all(isinstance(key, str) and key for key in fields) or len(set(fields)) != 3:
            raise ValueError("Provide three distinct unit, control and intervention columns")
        sign = source.get("difference")
        if sign not in {"control_minus_intervention", "intervention_minus_control"}:
            raise ValueError("Declare the sign of the paired difference")
        reader = csv.DictReader(io.StringIO(contents.decode("utf-8-sig")))
        if not set(fields) <= set(reader.fieldnames or []):
            raise ValueError("The CSV lacks registered paired columns")
        seen = set()
        differences = []
        for row in reader:
            unit, before, after = (row[key] for key in fields)
            if not unit or unit in seen:
                raise ValueError("Each paired measurement must have a unique nonempty unit")
            seen.add(unit)
            delta = number(before) - number(after)
            differences.append(number(delta if sign == "control_minus_intervention" else -delta))
        if len(differences) < 2:
            raise ValueError("At least two measured pairs are required")
        return number(math.fsum(differences) / len(differences)), len(differences)
    raise ValueError("Unknown observation metric source")


def import_observation(store: ResearchStore, manifest: Path, project: str | None = None) -> dict:
    data = json.loads(read_bounded(manifest, 16_000))
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("source"), dict):
        raise ValueError("Expected an observation manifest with version 1 and a source")
    fields = {key: data.get(key) for key in ("hypothesis", "metric", "note", "artifact", "sha256")}
    if any(not isinstance(value, str) or not value.strip() for value in fields.values()):
        raise ValueError("The observation manifest is missing required text fields")
    if len(fields["note"]) > 2_000 or len(fields["metric"]) > 420:
        raise ValueError("Observation note or metric is too long")
    name = fields["artifact"]
    directory = manifest.resolve().parent
    target = (directory / name).resolve()
    if Path(name).name != name or target.parent != directory or target.suffix.lower() not in {".csv", ".json"}:
        raise ValueError("The measurement artifact must be a sibling CSV or JSON file")
    contents = read_bounded(target, 5_000_000)
    sha256 = hashlib.sha256(contents).hexdigest()
    if sha256 != fields["sha256"]:
        raise ValueError("The measurement artifact hash does not match")
    if project is not None and store.conn.execute("SELECT 1 FROM research_hypotheses WHERE id=? AND project=?",
                                                  (fields["hypothesis"], project)).fetchone() is None:
        raise ValueError("The observation is for a different research project")
    value, samples = metric_value(data["source"], contents)
    fingerprint = hashlib.sha256(dump([sha256, fields["metric"]]).encode()).hexdigest()
    provenance = {"metric": fields["metric"], "artifact_sha256": sha256, "fingerprint": fingerprint,
                  "metric_source": data["source"], "samples": samples, "artifact": name}
    return store.feedback(fields["hypothesis"], "experiment", fields["note"], value=value, reference=name,
                          provenance=provenance)
