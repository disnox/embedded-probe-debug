#!/usr/bin/env python3
"""Render timestamped CSV evidence using an explicit, probe-independent plot configuration."""

import argparse
import json
import math
from pathlib import Path

from waveform_capture import TIME_SCALES, capture_coverage, finite, gap_indices, gap_limit, read_capture, window_bounds


KINDS = {"continuous", "line", "noise", "comparison", "wrapped", "state"}
TRACE_STYLES = ("line", "points", "line_points")
COLORS = ("#12638b", "#b94f1a", "#1b795e", "#75469a", "#58677c", "#a83356")


def event_marks(config, times, channels, gaps):
    marks = []
    for event in config.get("events", []):
        start = finite(event["time_s"])
        end = finite(event.get("end_s", start))
        if end < start:
            raise ValueError(f"event interval ends before it starts: {event['label']}")
        marks.append((start, end, event["label"]))
    for panel in config["panels"]:
        if panel.get("kind") != "state":
            continue
        for series in panel["series"]:
            transitions = {finite(key): label for key, label in series.get("edge_labels", {}).items()}
            if transitions:
                values = channels[series["column"]]
                for index, (previous, value) in enumerate(zip(values, values[1:]), start=1):
                    if index not in gaps and math.isfinite(previous) and value != previous and value in transitions:
                        marks.append((times[index], times[index], transitions[value] + " (observed)"))
    return sorted(set(marks))


def draw_series(axis, panel, series, x, values, gaps, color, period, style_override):
    kind = panel.get("kind", "continuous")
    label = series.get("label", series["column"])
    style = style_override if kind != "state" else None
    if style is None:
        default = "step" if kind == "state" else "line"
        style = series.get("style", "points" if series.get("points", False) else panel.get("style", default))
    if style not in (*TRACE_STYLES, "step"):
        raise ValueError(f"unsupported drawing style for {label!r}: {style}")
    if style == "points":
        axis.scatter(x, values, s=6, color=color, label=label, zorder=3)
        return
    wrap = panel.get("wrap", "vertical")
    wraps = []
    x_line, y_line = [], []
    for index, (position, value) in enumerate(zip(x, values)):
        if index in gaps:
            # End a held state at the last observed sample before the gap.
            x_line.append(x[index - 1])
            y_line.append(math.nan)
        elif period is not None and index > 0:
            previous = values[index - 1]
            if math.isfinite(previous) and math.isfinite(value) and abs(value - previous) > period / 2:
                if wrap == "vertical":
                    # At the first post-wrap timestamp, connect the two measured angles.
                    x_line.append(position)
                    y_line.append(previous)
                else:
                    x_line.append(x[index - 1])
                    y_line.append(math.nan)
                wraps.append(index)
        x_line.append(position)
        y_line.append(value)
    marker_indices = [index for index, value in enumerate(y_line) if math.isfinite(value)
                      and (index == 0 or not math.isfinite(y_line[index - 1]))
                      and (index == len(y_line) - 1 or not math.isfinite(y_line[index + 1]))]
    reference = series.get("role") == "reference"
    faint = kind == "noise" and series.get("role") != "trend"
    axis.plot(x_line, y_line, color=color, label=label, linewidth=0.85 if faint else 1.35,
              alpha=0.65 if faint else 1, linestyle="--" if reference else "-",
              drawstyle="steps-post" if style == "step" else "default",
              marker=".", markersize=4, markevery=marker_indices, zorder=3)
    if style == "line_points":
        axis.scatter(x, values, s=7, color=color, zorder=4)
    if wraps:
        axis.scatter([x[index] for index in wraps], [values[index] for index in wraps],
                     s=15, facecolors="white", edgecolors=color, linewidths=0.9, zorder=4)


def render(config, csv_path, output, window, font, capture=None, style_override=None):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt
    from matplotlib.ticker import MaxNLocator

    matplotlib.rcParams.update({"axes.spines.top": False, "axes.spines.right": False,
                                "path.simplify": False, "axes.unicode_minus": False})
    if font:
        font_manager.fontManager.addfont(str(font))
        matplotlib.rcParams["font.family"] = font_manager.FontProperties(fname=font).get_name()

    panels = config["panels"]
    if not panels or any(not panel["series"] or panel.get("kind", "line") not in KINDS for panel in panels):
        raise ValueError("each plot requires one or more panels with a supported kind and at least one series")
    series_by_column = {series["column"]: (series, panel.get("unit", ""))
                        for panel in panels for series in panel["series"]}
    clock = capture["time"] if capture is not None else config["time"]
    if capture is not None and "time" in config and config["time"] != clock:
        raise ValueError("capture and view declare different time settings")
    required = capture.get("required_columns", []) if capture is not None else []
    times, channels = read_capture(csv_path, clock, set(series_by_column).union(required))
    report = capture_coverage(capture, times, channels) if capture is not None else None
    channels = {column: channels[column] for column in series_by_column}
    limit = gap_limit(clock)
    all_marks = event_marks(config, times, channels, gap_indices(times, limit))
    lo, hi = window_bounds(window) if window is not None else (times[0], times[-1])
    selected = [index for index, t in enumerate(times) if lo <= t <= hi]
    if not selected:
        raise ValueError("no samples in the requested window")
    times = times[selected[0]:selected[-1] + 1]
    channels = {column: values[selected[0]:selected[-1] + 1] for column, values in channels.items()}
    gaps = gap_indices(times, limit)
    marks = [(max(lo, start), min(hi, end), name) for start, end, name in all_marks if end >= lo and start <= hi]
    span = hi - lo
    unit = "µs" if span < 0.001 else "ms" if span < 1 else "s"
    scale = TIME_SCALES[unit]
    x = [t / scale for t in times]

    summary = [f"{lo / scale:.5g}–{hi / scale:.5g} {unit} ({span / scale:.4g} {unit})", f"n={len(times)}"]
    missing = sum(not math.isfinite(value) for values in channels.values() for value in values)
    interval_summary = f"gaps={len(gaps)}" if math.isfinite(limit) else "gap threshold unspecified"
    summary.extend((f"empty values={missing}", interval_summary, f"markers={len(marks)}"))
    if report is not None:
        summary.append(f"capture={report['status']}")
    stats = []
    for column in config.get("summary", []):
        series, display_unit = series_by_column[column]
        values = [value for value in channels[column] if math.isfinite(value)]
        label = series.get("label", column)
        stats.append(f"{label} {min(values):.4g} to {max(values):.4g} {display_unit}".strip() if values else f"{label} n=0")

    heights = [0.62 if panel.get("kind") == "state" else 1.35 for panel in panels]
    figure, axes = plt.subplots(len(panels) + 1, figsize=(12, sum(heights) + 1.9), squeeze=False,
                                height_ratios=[1.05, *heights], layout="constrained")
    header, *axes = axes[:, 0]
    header.set_axis_off()
    header.text(0, 0.99, config["title"], fontsize=17, fontweight="bold", va="top", color="#172536")
    header.text(0, 0.66, "  |  ".join([*config.get("context", []), clock["source"]]), va="top", fontsize=9, color="#415165")
    header.text(0, 0.36, "  ·  ".join(summary), va="top", fontsize=9, color="#415165")
    if stats:
        header.text(0, 0.11, "   |   ".join(stats), va="top", fontsize=8.5, color="#415165")

    for axis, panel in zip(axes, panels):
        if axis is not axes[0]:
            axis.sharex(axes[0])
        kind = panel.get("kind", "continuous")
        label, panel_unit = panel["label"], panel.get("unit")
        axis.set_ylabel(f"{label} ({panel_unit})" if panel_unit else label, fontsize=9)
        axis.tick_params(axis="both", labelsize=8)
        axis.grid(color="#92a7b8", alpha=0.25, linewidth=0.6)
        axis.margins(y=0.09)
        if "baseline" in panel:
            axis.axhline(finite(panel["baseline"]), color="#6d8193", linewidth=0.8, zorder=2)
        period = None
        if kind == "wrapped":
            period = finite(panel["period"])
            if period <= 0 or panel.get("wrap", "vertical") not in {"vertical", "break"}:
                raise ValueError("wrapped panel requires a positive period and vertical or break mode")
            origin = finite(panel.get("origin", 0))
            labels = ["0", "π", "2π"] if origin == 0 and math.isclose(period, math.tau) and panel_unit == "rad" else None
            axis.set_yticks([origin, origin + period / 2, origin + period], labels)
        for index, series in enumerate(panel["series"]):
            color = series.get("color", COLORS[0 if kind == "comparison" else index % len(COLORS)])
            draw_series(axis, panel, series, x, channels[series["column"]], gaps, color, period, style_override)
        if kind == "state":
            present = {value for series in panel["series"] for value in channels[series["column"]] if math.isfinite(value)}
            if panel.get("binary", False):
                if not present <= {0, 1}:
                    raise ValueError(f"binary panel {label!r} requires values of 0 or 1")
                axis.set_ylim(-0.2, 1.2)
                axis.set_yticks([0, 1])
            else:
                axis.yaxis.set_major_locator(MaxNLocator(nbins=3, integer=True))
        if len(panel["series"]) > 1:
            axis.legend(loc="upper left", bbox_to_anchor=(1.005, 1), borderaxespad=0, frameon=False, fontsize=8)
        for start, end, _ in marks:
            if start < end:
                axis.axvspan(start / scale, end / scale, color="#91a7b9", alpha=.12, zorder=0)
            else:
                axis.axvline(start / scale, color="#657b91", linewidth=.75, alpha=.75, linestyle="--", zorder=2)
        axis.tick_params(axis="x", labelbottom=axis is axes[-1])
    for index, (start, _, label) in enumerate(marks):
        right = start > (lo + hi) / 2
        axes[0].annotate(label, xy=(start / scale, 1), xycoords=axes[0].get_xaxis_transform(),
                         xytext=(-3 if right else 3, 3 + 11 * (index % 2)), textcoords="offset points",
                         ha="right" if right else "left", va="bottom", fontsize=8, color="#415165")
    axes[-1].set(xlim=(lo / scale, hi / scale), xlabel=f"{clock.get('label', 'Time')} ({unit})")
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=160, facecolor="white")
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="timestamped CSV, UTF-8")
    parser.add_argument("config", type=Path, help="waveform view configuration, JSON")
    parser.add_argument("output", type=Path, help="output .png or .svg")
    parser.add_argument("--capture", dest="capture_record", type=Path, help="capture record JSON")
    parser.add_argument("--style", choices=TRACE_STYLES, help="override the drawing style for non-state panels")
    parser.add_argument("--window", nargs=2, type=float, metavar=("START_S", "END_S"))
    parser.add_argument("--font", type=Path, help="local font file for labels")
    args = parser.parse_args()
    if args.output.suffix.lower() not in {".png", ".svg"}:
        parser.error("output extension must be .png or .svg")
    try:
        config = json.loads(args.config.read_text(encoding="utf-8-sig"))
        capture = json.loads(args.capture_record.read_text(encoding="utf-8-sig")) if args.capture_record else None
        render(config, args.capture, args.output, args.window, args.font, capture=capture, style_override=args.style)
    except ModuleNotFoundError as error:
        if error.name != "matplotlib":
            raise
        parser.error("Matplotlib is required for rendering")
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
