"""Run only the bounded, declarative synthetic experiments defined in this file."""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import statistics
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


RECIPES = {
    "paired_estimators": {
        "metric": "paired_estimators.mse_gain", "bounds": [-25, 25],
        "parameters": {"seed": [0, 1_000_000], "replicates": [4, 24], "samples": [8, 384],
                       "noise_pct": [1, 100], "shift_pct": [0, 200], "shrink_pct": [1, 95]},
        "design": "Synthetic Gaussian measurements of a known shifted value; compare their sample mean against shrinkage to zero. Metric: mean of baseline minus shrinkage squared error over independent replicates.",
    },
    "channel_shift": {
        "metric": "channel_shift.scene_minus_acquisition", "bounds": [-1, 1],
        "parameters": {"seed": [0, 1_000_000], "replicates": [4, 12], "side": [8, 40], "shift_pct": [5, 40]},
        "design": "Synthetic float RGB, crossed scene chromatic bias and acquisition attenuation, same texture per replicate. Compare gray balance and exact known-gain inversion. Metric: mean of scene effect minus acquisition effect on the paired normalized RGB RMSE gain. Effects are the maximum absolute paired change along each factor.",
    },
    "image_robust_location": {
        "metric": "image_robust_location.mae_gain", "bounds": [-1, 1],
        "parameters": {"seed": [0, 1_000_000], "replicates": [4, 24], "side": [8, 40],
                       "outlier_pct": [0, 45], "noise_pct": [0, 10]},
        "design": "Synthetic grayscale images with a constant clean brightness, bounded noise, and independently sampled impulse noise. Compare per-image mean and median against the clean brightness. Metric: mean paired absolute error gain of median over mean.",
    },
}


@dataclass(frozen=True)
class ExperimentPolicy:
    enabled: bool = False
    recipes: tuple[str, ...] = ()
    wall_seconds: int = 4

    @classmethod
    def load(cls, value: object) -> ExperimentPolicy:
        if not isinstance(value, dict) or value.keys() - {"enabled", "recipes", "wall_seconds"}:
            raise ValueError("Experiments require a bounded local allowlist")
        enabled, recipes, wall = value.get("enabled", False), value.get("recipes", []), value.get("wall_seconds", 4)
        if (type(enabled) is not bool or not isinstance(recipes, list) or type(wall) is not int or not 1 <= wall <= 10
                or any(not isinstance(name, str) or name not in RECIPES for name in recipes)):
            raise ValueError("Invalid experiment permission, recipe or wall_seconds")
        if enabled and not recipes:
            raise ValueError("Enabled experimentation requires an explicit recipe allowlist")
        return cls(enabled, tuple(dict.fromkeys(recipes)), wall)

    def schema(self) -> dict:
        return {name: RECIPES[name] for name in self.recipes} if self.enabled else {}

    def offers(self, seed: int) -> dict:
        choices = {}
        for name, recipe in self.schema().items():
            design_key = {"paired_estimators": "shift_pct", "channel_shift": "shift_pct",
                          "image_robust_location": "outlier_pct"}[name]
            for variant in (1, 2):
                params = {key: (low + high) // 2 for key, (low, high) in recipe["parameters"].items()}
                low, high = recipe["parameters"][design_key]
                params[design_key] = low + (high - low) * variant // 3
                params["seed"] = seed
                spec = {"recipe": name, "scope": "synthetic", "parameters": params}
                choices[f"X{len(choices) + 1}"] = {"spec": spec, "metric": recipe["metric"], "design": recipe["design"]}
        return choices


def specification(value: object, names: tuple[str, ...]) -> dict:
    if not isinstance(value, dict) or value.keys() != {"recipe", "parameters", "scope"} or value["scope"] != "synthetic":
        raise ValueError("synthetic declarative spec required")
    name, params = value["recipe"], value["parameters"]
    if not isinstance(name, str) or name not in names or name not in RECIPES:
        raise ValueError("recipe not permitted")
    schema = RECIPES[name]["parameters"]
    if not isinstance(params, dict) or params.keys() != schema.keys() or any(
        type(params[key]) is not int or not low <= params[key] <= high for key, (low, high) in schema.items()
    ):
        raise ValueError("unknown, missing or out-of-range parameters")
    return {"recipe": name, "scope": "synthetic", "parameters": {key: params[key] for key in schema}}


def registration(proposal: dict, requested: object, policy: ExperimentPolicy) -> dict:
    if requested is None:
        return {"status": "external", "reason": "no_compatible_synthetic_recipe"}
    try:
        spec = specification(requested, policy.recipes if policy.enabled else ())
        entry = RECIPES[spec["recipe"]]
        test = proposal["test"]
        if test["metric"] != entry["metric"] or not entry["bounds"][0] <= test["threshold"] <= entry["bounds"][1]:
            raise ValueError("threshold or metric does not match the executable recipe")
        return {"status": "registered", "spec": spec, "metric": entry["metric"], "design": entry["design"]}
    except ValueError as exc:
        return {"status": "external", "reason": str(exc)}


def clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def paired_estimators(rng: random.Random, p: dict) -> float:
    truth = p["shift_pct"] / 100
    baseline = statistics.fmean(rng.gauss(truth, p["noise_pct"] / 100) for _ in range(p["samples"]))
    adjusted = baseline * (1 - p["shrink_pct"] / 100)
    return (baseline - truth) ** 2 - (adjusted - truth) ** 2


def channel_shift(rng: random.Random, p: dict) -> float:
    power = p["shift_pct"] / 100
    pixels = [rng.uniform(0.2, 0.65) for _ in range(p["side"] ** 2)]
    results = {}
    for scene in (0, 1):
        for acquisition in (0, 1):
            bias = (1 + power, 1, 1 - power) if scene else (1, 1, 1)
            gain = (1 - power, 1 - power / 2, 1) if acquisition else (1, 1 - power / 2, 1 - power)
            truth = [[clamp(pixel * factor) for pixel in pixels] for factor in bias]
            observed = [[v * g for v in row] for row, g in zip(truth, gain)]
            means = [statistics.fmean(row) for row in observed]
            target = statistics.fmean(means)
            grey_error, reference_error = 0.0, 0.0
            for raw, reference, avg, g in zip(observed, truth, means, gain):
                grey_error += sum((clamp(v * target / avg) - t) ** 2 for v, t in zip(raw, reference))
                reference_error += sum((clamp(v / g) - t) ** 2 for v, t in zip(raw, reference))
            results[scene, acquisition] = (math.sqrt(grey_error) - math.sqrt(reference_error)) / math.sqrt(len(pixels) * 3)
    scene_effect = max(abs(results[1, i] - results[0, i]) for i in (0, 1))
    acquisition_effect = max(abs(results[i, 1] - results[i, 0]) for i in (0, 1))
    return scene_effect - acquisition_effect


def image_robust_location(rng: random.Random, p: dict) -> float:
    truth, noise = rng.uniform(0.15, 0.85), p["noise_pct"] / 100
    pixels = [rng.choice((0.0, 1.0)) if rng.randrange(100) < p["outlier_pct"] else clamp(truth + rng.uniform(-noise, noise))
              for _ in range(p["side"] ** 2)]
    return abs(statistics.fmean(pixels) - truth) - abs(statistics.median(pixels) - truth)


KERNELS = {"paired_estimators": paired_estimators, "channel_shift": channel_shift,
           "image_robust_location": image_robust_location}


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def kernel_id() -> str:
    return hashlib.sha256(Path(__file__).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def design_id(spec: dict, kernel: str) -> str:
    return hashlib.sha256(canonical({"spec": spec, "kernel": kernel, "python": list(sys.version_info[:3])})).hexdigest()


def worker() -> None:
    if sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (192 * 1024**2, 192 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (2, 3))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    raw = sys.stdin.buffer.read(8193)
    if len(raw) > 8192:
        raise ValueError("oversize worker request")
    spec = specification(json.loads(raw), tuple(RECIPES))
    name, params = spec["recipe"], spec["parameters"]
    rng = random.Random(params["seed"])
    values = [round(KERNELS[name](random.Random(rng.getrandbits(48)), params), 12) for _ in range(params["replicates"])]
    sys.stdout.buffer.write(canonical({"spec_sha256": hashlib.sha256(canonical(spec)).hexdigest(),
                                       "metric": RECIPES[name]["metric"], "replicates": values,
                                       "value": round(statistics.fmean(values), 12)}))


def valid_measurement(spec: dict, result: object) -> bool:
    if not isinstance(result, dict):
        return False
    entry = RECIPES[spec["recipe"]]
    values = result.get("replicates")
    low, high = entry["bounds"]
    return (result.get("spec_sha256") == hashlib.sha256(canonical(spec)).hexdigest()
            and result.get("metric") == entry["metric"] and isinstance(values, list)
            and len(values) == spec["parameters"]["replicates"]
            and all(type(value) in {int, float} and low <= value <= high for value in values)
            and type(result.get("value")) in {int, float} and result["value"] == round(statistics.fmean(values), 12))


def launch(spec: dict, timeout: int) -> dict:
    env = {key: value for key, value in os.environ.items() if key.upper() in {"SYSTEMROOT", "WINDIR"}}
    with tempfile.TemporaryDirectory(prefix="day-experiment-") as directory:
        try:
            command = ([str(Path(sys.executable).with_name("CabinetWorker.exe")), "cpu"] if getattr(sys, "frozen", False)
                       else [sys.executable, "-I", "-S", str(Path(__file__).resolve())])
            proc = subprocess.run(command, input=canonical(spec), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                  cwd=directory, env=env, capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"status": "timeout"}
    if proc.returncode or len(proc.stdout) > 8192:
        return {"status": "worker_error"}
    try:
        result = json.loads(proc.stdout)
        if not valid_measurement(spec, result):
            return {"status": "invalid_measurement"}
        return {"status": "measured", "data": result}
    except (ValueError, TypeError, KeyError):
        return {"status": "invalid_measurement"}


if __name__ == "__main__":
    worker()
