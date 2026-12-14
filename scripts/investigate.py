"""Rank evidence for explicit diagnostic hypotheses over repeated v2 regression runs."""

from __future__ import annotations

import argparse
from pathlib import Path

if __package__:
    from . import contract_v2 as c, diagnose
else:
    import contract_v2 as c
    import diagnose


def evaluate(rule: dict, pair: dict, side: str) -> dict:
    group, key = rule["metric"]
    threshold = rule["threshold"]
    c.require(c.is_number(threshold) and rule["when"] in ("above", "below"), "invalid rule")
    item = pair["metrics"].get(group, {}).get(key, {})
    value = item.get(side)
    observed = None if not c.is_number(value) else (value > threshold if rule["when"] == "above" else value < threshold)
    return dict(rule=rule, value=value, observed=observed)


def investigate(root: Path) -> dict:
    spec, evidence = c.verify_regression(root, through="analysis")
    task = spec["diagnosis"]
    comp = c.load_json(root / "analysis/comparisons.json")
    findings = []
    for i, pair in enumerate(comp["results"], 1):
        if not pair["comparable"]:
            findings.append(dict(run=i, state="incomparable", reason=pair["reason"], missing=[], channels={}))
            continue
        base = diagnose.diagnose(root / "raw/run-0", task)
        current = diagnose.diagnose(root / f"raw/run-{i}", task)
        ranked = []
        for hypothesis in current["hypotheses"]:
            check = hypothesis["check"]
            rules = task.get("rules", {}).get(check, [])
            before = [evaluate(r, pair, "before") for r in rules]
            after = [evaluate(r, pair, "after") for r in rules]
            votes = [v["observed"] for v in after]
            if not votes or None in votes or hypothesis["needs_sync"]:
                state = "insufficient"
            elif all(votes):
                state = "supported"
            elif any(votes):
                state = "mixed"
            elif all(v["observed"] is True for v in before):
                state = "symptom_cleared"
            else:
                state = "counterevidence"
            ranked.append(dict(hypothesis, state=state, before=before, after=after))
        priority = ["supported", "mixed", "insufficient", "symptom_cleared", "counterevidence"]
        ranked.sort(key=lambda item: priority.index(item["state"]))
        missing = list(dict.fromkeys(k for h in ranked if h["state"] in priority[:3] for k in h["missing"]))
        next_step = "recapture" if missing or any(h["state"] in ("mixed", "insufficient") for h in ranked) else "review"
        findings.append(
            dict(
                run=i,
                state=next_step,
                hypotheses=ranked,
                missing=missing,
                baseline_events=base["facts"]["events"],
                events=current["facts"]["events"],
                budget=current.get("budget"),
                channels=current["recapture"],
            )
        )
    return dict(
        version=c.SCHEMA_VERSION,
        experiment_id=spec["experiment_id"],
        evidence=evidence,
        root_cause="unconfirmed",
        runs=findings,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("experiment", type=Path)
    a = cli.parse_args()
    try:
        c.save_json(a.experiment / "findings.json", investigate(a.experiment))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        cli.error(str(exc))
