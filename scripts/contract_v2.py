"""Unified v2 contract validator and I/O helpers for the five embedded skills.

Canonical source: embedded-skill-specs/scripts/contract_v2.py.
Keep identical LF copies in all five skill repositories; verified by verify.py peers.
Pure Python stdlib, read-only verification, zero cross-repo imports.
"""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path, PureWindowsPath
import re

SPEC_NAME = "embedded-skill-specs"
SPEC_VERSION = "2.0.0"
EXP_FORMAT = "embedded-exp-v2"
SCHEMA_VERSION = 2

LEVELS = ("host", "simulation", "board")
VERDICTS = ("pass", "fail", "inconclusive", "blocked", "not_run")
VERDICT_PRIORITY = ("fail", "inconclusive", "blocked", "not_run", "pass")
FROZEN_REVIEW_FILES = ("origin.json", "quality.json", "samples.csv", "metrics.json")

_SHA_RE = re.compile(r"^[0-9a-f]{64}$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{7,64}$")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def is_text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def is_number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def sha256_bytes(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, f"duplicate JSON key {key!r}")
        obj[key] = value
    return obj


def _invalid_constant(value):
    raise ValueError(f"non-finite JSON constant {value!r}")


def parse_json(text: str):
    doc = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
    json.dumps(doc, allow_nan=False)
    return doc


def load_json(path: Path):
    return parse_json(Path(path).read_text(encoding="utf-8-sig"))


def save_json(path: Path, data, *, overwrite: bool = False) -> str:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    raw = payload.encode("utf-8")
    if overwrite:
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(raw)
        tmp.replace(path)
    else:
        with path.open("xb") as out:
            out.write(raw)
    return sha256_bytes(raw)


def local_file(root: Path, rel: str) -> Path:
    require(
        is_text(rel)
        and not PureWindowsPath(rel).anchor
        and "\\" not in rel
        and ":" not in rel
        and ".." not in Path(rel).parts,
        f"invalid relative path {rel!r}",
    )
    resolved_root = Path(root).resolve(strict=True)
    target = (resolved_root / rel).resolve(strict=True)
    require(target.is_relative_to(resolved_root) and target.is_file(), f"not a local file {rel!r}")
    return target


def unique_strings(items, label: str = "list") -> set[str]:
    require(
        isinstance(items, list) and all(is_text(item) for item in items) and len(items) == len(set(items)),
        f"{label} must be an array of distinct non-empty strings",
    )
    return set(items)


def indexed(items, key: str = "case_id") -> dict[str, dict]:
    require(isinstance(items, list), f"expected array for {key}")
    result = {}
    for row in items:
        require(isinstance(row, dict), f"expected object item for {key}")
        name = row.get(key)
        require(is_text(name) and name not in result, f"duplicate or empty {key}: {name!r}")
        result[name] = row
    return result


def check_window(pair) -> list[float]:
    require(
        isinstance(pair, list)
        and len(pair) == 2
        and all(is_number(v) for v in pair)
        and pair[0] < pair[1],
        "window_s must be an increasing pair of finite numbers",
    )
    return pair


def aggregate_verdict(statuses) -> str:
    values = list(statuses)
    if not values:
        return "not_run"
    for item in values:
        require(item in VERDICTS, f"invalid verdict {item!r}")
    for candidate in VERDICT_PRIORITY:
        if candidate in values:
            return candidate
    return "not_run"


def check_experiment_meta(meta: dict) -> dict:
    require(isinstance(meta, dict), "experiment.json must be an object")
    require(meta.get("format") == EXP_FORMAT, f"unsupported experiment format {meta.get('format')!r}")
    require(type(meta.get("version")) is int and meta["version"] == SCHEMA_VERSION, "unsupported experiment version")
    require(is_text(meta.get("experiment_id")), "missing experiment_id")
    kind = meta.get("kind")
    require(kind in ("verification", "regression"), f"invalid experiment kind {kind!r}")
    level = meta.get("level")
    require(level in LEVELS, f"invalid level {level!r}")
    require(isinstance(meta.get("conditions"), dict), "conditions must be an object")
    unique_strings(meta.get("remaining_validation"), "remaining_validation")
    if "allowed_observations" in meta:
        unique_strings(meta["allowed_observations"], "allowed_observations")
    if meta.get("retest_of") is not None:
        require(is_text(meta["retest_of"]), "invalid retest_of")
    if "retest_attempt" in meta:
        require(type(meta["retest_attempt"]) is int and meta["retest_attempt"] >= 0, "invalid retest_attempt")
    base = meta.get("baseline")
    require(isinstance(base, dict), "missing baseline object")
    if level == "board":
        board_id = base.get("board_id")
        require(
            is_text(board_id) and board_id.strip().lower() not in ("unknown", "unverified"),
            "board level requires verified board_id",
        )
        require(
            is_text(base.get("firmware_commit")) and bool(_COMMIT_RE.fullmatch(base["firmware_commit"])),
            "board level requires firmware_commit",
        )
        has_img = any(
            is_text(base.get(k)) and bool(_SHA_RE.fullmatch(base[k]))
            for k in ("firmware_sha256", "elf_sha256")
        )
        require(has_img, "board level requires firmware_sha256 or elf_sha256")
    else:
        has_input = (
            any(is_text(base.get(k)) and bool(_COMMIT_RE.fullmatch(base[k])) for k in ("git_head", "firmware_commit"))
            or (is_text(base.get("source_sha256")) and bool(_SHA_RE.fullmatch(base["source_sha256"])))
            or is_text(base.get("build"))
        )
        require(has_input, "offline level requires git_head, firmware_commit, source_sha256 or build")
    return meta


def _verify_evidence_ref(root: Path, ref: dict, *, read_json: bool = False):
    require(isinstance(ref, dict), "evidence reference must be an object")
    path = local_file(root, ref.get("path"))
    require(path.stat().st_size > 0, f"empty evidence file {ref.get('path')!r}")
    digest = sha256_file(path)
    require(digest == ref.get("sha256"), f"hash mismatch for {ref.get('path')!r}")
    if read_json:
        return load_json(path)
    return None


def _inspect_case(root: Path, planned: dict, result: dict, level: str, profile: dict, allowed: set[str] | None) -> dict:
    cid = planned["case_id"]
    spec = planned["definition"]
    eligible = spec["level"] == level and unique_strings(spec["requires"], "requires") <= unique_strings(
        profile["capabilities"], "capabilities"
    )
    require(planned["status"] == ("eligible" if eligible else "blocked"), f"{cid}: plan eligibility mismatch")
    status = result["status"]
    require(status in VERDICTS, f"{cid}: invalid status {status!r}")
    if status in ("pass", "fail"):
        require(eligible and is_text(result.get("actual")), f"{cid}: {status} requires eligible case and actual text")
    if status != "pass":
        require(is_text(result.get("reason")), f"{cid}: {status} requires reason")
    required_obs = unique_strings(spec["observations"], f"{cid}.observations")
    require(bool(required_obs) and bool(unique_strings(spec["expected"], f"{cid}.expected")), f"{cid}: missing criteria")
    refs = result.get("evidence")
    require(isinstance(refs, list), f"{cid}: evidence must be an array")
    observed = set()
    for ref in refs:
        _verify_evidence_ref(root, ref)
        observed.update(unique_strings(ref.get("observations"), f"{cid}.evidence.observations"))
    if allowed is not None:
        require(observed <= allowed, f"{cid}: observations outside allowed_observations")
    if status == "pass":
        require(bool(refs) and required_obs <= observed, f"{cid}: missing observations {sorted(required_obs - observed)}")
    coverage_status = None
    if "window_s" in spec:
        check_window(spec["window_s"])
        if status == "pass":
            require("coverage" in result, f"{cid}: window_s requires coverage")
    if "coverage" in result:
        cref = result["coverage"]
        require(is_text(cref.get("clock")), f"{cid}: coverage missing clock")
        if "clock" in spec:
            require(spec["clock"] == cref["clock"], f"{cid}: coverage clock mismatch")
        cov = _verify_evidence_ref(root, cref, read_json=True)
        if "clock" in cov:
            require(cov["clock"] == cref["clock"], f"{cid}: coverage file clock mismatch")
        if "raw_sha256" in cov:
            require(
                any(item["sha256"] == cov["raw_sha256"] for item in refs),
                f"{cid}: coverage raw_sha256 does not match evidence",
            )
        coverage_status = cov.get("status")
        require(coverage_status in ("covered", "partial", "unverified"), f"{cid}: invalid coverage status")
        if "window_s" in spec and status == "pass":
            start, end = spec["window_s"]
            left, right = check_window(cov.get("actual_window_s"))
            require(
                coverage_status == "covered"
                and cov.get("window_s") == spec["window_s"]
                and left <= start
                and right >= end,
                f"{cid}: incomplete coverage window for pass",
            )
    return {
        "case_id": cid,
        "status": status,
        "observations": sorted(observed),
        "missing": sorted(required_obs - observed),
        "coverage": coverage_status,
        "reason": result.get("reason"),
    }


def verify_regression(root: Path, through: str = "inputs") -> tuple[dict, dict[str, str]]:
    """Verify a v2 regression experiment through inputs|analysis|debug|testing|report."""
    root = Path(root).resolve(strict=True)
    meta = check_experiment_meta(load_json(local_file(root, "experiment.json")))
    require(meta["kind"] == "regression", "expected regression experiment")
    cfg = meta.get("comparison")
    records = meta.get("records")
    require(isinstance(cfg, dict) and isinstance(records, list), "regression requires comparison and records")
    runs = cfg.get("runs")
    require(isinstance(runs, list) and 2 <= len(runs) <= 32 and len(runs) == len(records), "run count mismatch")
    evidence = {"experiment.json": sha256_file(root / "experiment.json")}
    for i, (run, rec) in enumerate(zip(runs, records)):
        require(run.get("review") == f"raw/run-{i}", f"unexpected run path {run.get('review')!r}")
        for name in FROZEN_REVIEW_FILES:
            path = local_file(root, f"raw/run-{i}/{name}")
            require(sha256_file(path) == rec.get(name), f"tampered run-{i}/{name}")
        origin = load_json(root / f"raw/run-{i}/origin.json")
        require(origin.get("samples_sha256") == rec["samples.csv"], f"run-{i} sample mismatch")
        env = origin.get("profile", {}).get("environment") or origin.get("recording", {}).get("environment")
        require(env == meta["level"] or (not env and meta["level"] != "board"), f"run-{i} level mismatch")
        if meta["level"] == "board":
            require(
                is_text(run.get("identity_evidence")) and run.get("session_id") == origin["profile"]["session_id"],
                f"run-{i} missing board identity or session_id mismatch",
            )
            require(
                is_text(run.get("elf_sha256")) and bool(_SHA_RE.fullmatch(run["elf_sha256"])),
                f"run-{i} board run requires elf_sha256",
            )
    if through == "inputs":
        return meta, evidence

    require(load_json(local_file(root, "cases.json")) == cfg, "cases.json differs from experiment comparison")
    receipt = load_json(local_file(root, "analysis/receipt.json"))
    require(
        sha256_file(root / "cases.json") == receipt.get("config_sha256")
        and sha256_file(root / "analysis/comparisons.json") == receipt.get("comparisons_sha256"),
        "analysis receipt hash mismatch",
    )
    comp = load_json(local_file(root, "analysis/comparisons.json"))
    require(comp.get("config") == cfg and len(comp.get("results", [])) == len(runs) - 1, "comparison mismatch")
    for i, pair in enumerate(comp["results"], 1):
        if pair.get("comparable"):
            for info, idx in ((pair["baseline"], 0), (pair["candidate"], i)):
                run = runs[idx]
                require(
                    info["sha256"] == records[idx]["samples.csv"]
                    and info["build"] == run["build"]
                    and info["condition"] == run["condition"],
                    f"pair-{i} identity mismatch",
                )
            require(sha256_file(local_file(root, f"analysis/pair-{i}/aligned.csv")) == pair["aligned_sha256"],
                    f"pair-{i} aligned.csv tampered")
            require(load_json(local_file(root, f"analysis/pair-{i}/comparison.json")) == pair,
                    f"pair-{i} comparison.json tampered")
    evidence["analysis/comparisons.json"] = sha256_file(root / "analysis/comparisons.json")
    if through == "analysis":
        return meta, evidence

    for stage, filename in (("debug", "findings.json"), ("testing", "results.json"), ("report", "report.json")):
        obj = load_json(local_file(root, filename))
        require(type(obj.get("version")) is int and obj["version"] == SCHEMA_VERSION, f"{filename} version mismatch")
        require(obj.get("experiment_id") == meta["experiment_id"], f"{filename} experiment_id mismatch")
        require(obj.get("evidence") == evidence, f"stale or tampered evidence chain in {filename}")
        if filename == "report.json":
            require(sha256_file(local_file(root, "report.md")) == obj.get("markdown_sha256"), "report.md tampered")
        evidence[filename] = sha256_file(root / filename)
        if through == stage:
            return meta, evidence
    raise ValueError(f"unknown stage {through!r}")


def verify_verification(root: Path) -> tuple[dict, int]:
    """Verify a v2 verification experiment directory (experiment + plan + results + optional claims)."""
    root = Path(root).resolve(strict=True)
    exp_path = local_file(root, "experiment.json")
    meta = check_experiment_meta(load_json(exp_path))
    require(meta["kind"] == "verification", "expected verification experiment")
    plan_path = local_file(root, "plan.json")
    plan = load_json(plan_path)
    require(type(plan.get("version")) is int and plan["version"] == SCHEMA_VERSION, "unsupported plan version")
    results = load_json(local_file(root, "results.json"))
    require(type(results.get("version")) is int and results["version"] == SCHEMA_VERSION, "unsupported results version")
    require(results.get("experiment_id") == meta["experiment_id"], "experiment_id mismatch")
    require(
        is_text(plan.get("profile_id"))
        and results.get("profile_id") == plan["profile_id"]
        and plan["profile"]["level"] == meta["level"]
        and results.get("level") == meta["level"],
        "profile or level mismatch",
    )
    ev = results.get("evidence")
    require(isinstance(ev, dict), "results missing evidence hash map")
    require(
        ev.get("experiment.json") == sha256_file(exp_path) and ev.get("plan.json") == sha256_file(plan_path),
        "experiment.json or plan.json changed after results",
    )
    selected = indexed(plan["cases"])
    actual = indexed(results["cases"])
    require(bool(selected) and selected.keys() == actual.keys(), "missing or unexpected case results")
    allowed = unique_strings(meta["allowed_observations"], "allowed_observations") if "allowed_observations" in meta else None
    cases = [_inspect_case(root, row, actual[cid], meta["level"], plan["profile"], allowed) for cid, row in selected.items()]
    expected_verdict = aggregate_verdict(c["status"] for c in cases)
    require(results.get("verdict") == expected_verdict, f"verdict {results.get('verdict')!r} != {expected_verdict!r}")

    claims_path = root / "claims.json"
    has_claims = claims_path.exists() or claims_path.is_symlink()
    if has_claims:
        claims = load_json(local_file(root, "claims.json"))
        require(type(claims.get("version")) is int and claims["version"] == SCHEMA_VERSION, "unsupported claims version")
        published = indexed(claims["cases"])
        require(
            claims.get("experiment_id") == meta["experiment_id"] and published.keys() == selected.keys(),
            "claims do not match experiment cases",
        )
        for case in cases:
            claim = published[case["case_id"]]
            require(
                claim["level"] == meta["level"]
                and claim["status"] == case["status"]
                and unique_strings(claim["observations"], "claim.observations") <= set(case["observations"]),
                f"unsupported claim for {case['case_id']}",
            )
    summary = {
        "experiment_id": meta["experiment_id"],
        "kind": "verification",
        "level": meta["level"],
        "verdict": expected_verdict,
        "claims_checked": has_claims,
        "cases": cases,
        "remaining_validation": meta["remaining_validation"],
    }
    return summary, int(expected_verdict != "pass")


def verify_experiment(root: Path, through: str = "testing") -> tuple[dict, int]:
    """Dispatch verification for either verification or regression v2 experiment directories."""
    root = Path(root).resolve(strict=True)
    meta = check_experiment_meta(load_json(local_file(root, "experiment.json")))
    if meta["kind"] == "verification":
        return verify_verification(root)
    spec, hashes = verify_regression(root, through=through)
    verdict = "not_run"
    if (root / "results.json").is_file() and through in ("testing", "report"):
        verdict = load_json(root / "results.json")["verdict"]
    summary = {
        "experiment_id": spec["experiment_id"],
        "kind": "regression",
        "level": spec["level"],
        "verdict": verdict,
        "evidence": hashes,
        "remaining_validation": spec["remaining_validation"],
    }
    return summary, int(verdict != "pass")


def check_resume(record: dict, baseline: str, owner: str, revision: int) -> tuple[dict, int]:
    """Verify task.json or checkpoint.json before resuming any multi-step work."""
    require(type(record.get("version")) is int and record["version"] == SCHEMA_VERSION, "unsupported resume version")
    rid = record.get("task_id") or record.get("experiment_id")
    require(
        is_text(rid)
        and is_text(record.get("baseline"))
        and is_text(record.get("owner"))
        and type(record.get("revision")) is int
        and record["revision"] >= 0,
        "invalid task or checkpoint record",
    )
    blockers = [
        key
        for key, observed in (("baseline", baseline), ("owner", owner), ("revision", revision))
        if observed != record[key]
    ]
    for op_id, op in indexed(record.get("operations", []), "id").items():
        require(is_text(op.get("intent")), f"operation {op_id} missing intent")
        if op.get("state") != "confirmed" or not is_text(op.get("receipt")):
            blockers.append(f"unconfirmed operation {op_id} (state={op.get('state')})")
    nxt = record.get("next")
    if nxt is None and isinstance(record.get("pending_cases"), list):
        nxt = record["pending_cases"][0] if record["pending_cases"] else None
    return (
        {
            "id": rid,
            "blockers": blockers,
            "review_only": True,
            "next": None if blockers else nxt,
        },
        int(bool(blockers)),
    )
