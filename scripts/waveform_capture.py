#!/usr/bin/env python3
"""Read timestamped capture data and check the coverage of a declared window."""

import argparse
import csv
import json
import math
from bisect import bisect_left, bisect_right
from pathlib import Path
from statistics import median


TIME_SCALES = {"s": 1, "ms": 1e-3, "µs": 1e-6, "us": 1e-6}


def finite(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"expected finite number, got {value!r}")
    return number


def read_capture(path, clock, columns):
    times, channels = [], {column: [] for column in columns}
    scale = TIME_SCALES[clock.get("unit", "s")]
    with path.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        headers = reader.fieldnames or []
        missing = {clock["column"], *columns} - set(headers)
        if missing or len(set(headers)) != len(headers):
            raise ValueError(f"missing CSV columns: {sorted(missing)} or duplicate headers")
        for row in reader:
            try:
                timestamp = finite(row[clock["column"]]) * scale
                if times and timestamp <= times[-1]:
                    raise ValueError("timestamps must be strictly increasing")
                times.append(timestamp)
                for column in columns:
                    raw = row[column].strip()
                    channels[column].append(finite(raw) if raw else math.nan)
            except (AttributeError, ValueError) as error:
                raise ValueError(f"CSV line {reader.line_num}: {error}") from error
    if len(times) < 2:
        raise ValueError("the capture must contain at least two timestamped rows")
    return times, channels


def gap_indices(times, limit):
    gaps = set()
    for index, (previous, current) in enumerate(zip(times, times[1:]), start=1):
        interval = current - previous
        if interval > limit and not math.isclose(interval, limit, rel_tol=1e-9):
            gaps.add(index)
    return gaps


def gap_limit(clock):
    if "max_gap_s" not in clock:
        return math.inf
    limit = finite(clock["max_gap_s"])
    if limit <= 0:
        raise ValueError("max_gap_s must be positive")
    return limit


def window_bounds(window):
    start, end = map(finite, window)
    if start >= end:
        raise ValueError("window must have increasing bounds in seconds")
    return start, end


def capture_coverage(capture, times, channels):
    mode = capture.get("mode")
    loss = capture.get("loss", "unknown")
    if mode not in {None, "continuous", "triggered", "snapshot"}:
        raise ValueError("capture mode must be continuous, triggered, or snapshot")
    if loss not in {"none", "detected", "unknown"}:
        raise ValueError("capture loss must be none, detected, or unknown")
    required = capture.get("required_columns", [])
    planned = window_bounds(capture["window_s"]) if "window_s" in capture else None
    start, end = planned or (times[0], times[-1])
    limit = gap_limit(capture["time"])
    first = bisect_left(times, start)
    stop = bisect_right(times, end)
    left = max(0, bisect_right(times, start) - 1)
    right = min(len(times) - 1, bisect_left(times, end))
    frame = range(left, right + 1)
    interval_indices = range(left + 1, right + 1)
    intervals = [times[index] - times[index - 1] for index in interval_indices]
    missing = {column: sum(not math.isfinite(channels[column][index]) for index in frame) for column in required}
    gaps = len(gap_indices(times, limit).intersection(interval_indices)) if math.isfinite(limit) else None

    problems = []
    unknowns = []
    if mode == "snapshot":
        problems.append("snapshot capture")
    elif mode is None:
        unknowns.append("capture mode unspecified")
    if planned is None:
        unknowns.append("required window unspecified")
    elif times[0] > start or times[-1] < end or first == stop:
        problems.append("required window not covered")
    if gaps:
        problems.append("sampling interval exceeded limit")
    elif gaps is None:
        unknowns.append("maximum sampling interval unspecified")
    if any(missing.values()):
        problems.append("required samples missing")
    elif not required:
        unknowns.append("required columns unspecified")
    if loss == "detected":
        problems.append("loss reported by capture source")
    elif loss != "none" or not capture.get("loss_evidence"):
        unknowns.append("source loss unverified")

    return {
        "status": "partial" if problems else "unverified" if unknowns else "covered",
        "mode": mode,
        "window_s": planned,
        "actual_window_s": [times[0], times[-1]],
        "samples": len(times),
        "samples_in_window": stop - first,
        "median_interval_s": median(intervals) if intervals else None,
        "max_interval_s": max(intervals, default=None),
        "max_gap_s": limit if math.isfinite(limit) else None,
        "gaps": gaps,
        "missing_by_column": missing,
        "loss": loss,
        "loss_evidence": capture.get("loss_evidence"),
        "problems": problems,
        "unknowns": unknowns,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture_csv", type=Path)
    parser.add_argument("capture_json", type=Path)
    parser.add_argument("--output", type=Path, help="write coverage JSON to this file")
    args = parser.parse_args()
    try:
        capture = json.loads(args.capture_json.read_text(encoding="utf-8-sig"))
        times, channels = read_capture(args.capture_csv, capture["time"], capture.get("required_columns", []))
        report = json.dumps(capture_coverage(capture, times, channels), ensure_ascii=False, indent=2) + "\n"
        if args.output:
            if args.output.resolve() in {args.capture_csv.resolve(), args.capture_json.resolve()}:
                raise ValueError("coverage output must be separate from capture inputs")
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(report, encoding="utf-8")
        else:
            print(report, end="")
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
