#!/usr/bin/env python3
"""Render timestamped CSV evidence using an explicit, probe-independent plot configuration."""

import argparse
import csv
import json
import math
from bisect import bisect_left, bisect_right
from pathlib import Path
from shutil import copyfile, rmtree

if __package__:
    from .waveform_capture import TIME_SCALES, capture_coverage, finite, gap_indices, gap_limit, read_capture, window_bounds
else:
    from waveform_capture import TIME_SCALES, capture_coverage, finite, gap_indices, gap_limit, read_capture, window_bounds


KINDS = {"continuous", "line", "noise", "comparison", "wrapped", "state", "residual", "trajectory"}
TRACE_STYLES = ("line", "points", "line_points")
FONTS = ["Microsoft YaHei", "SimHei", "Arial", "DejaVu Sans"]
DATA_ROLES = ("primary", "secondary", "comparison", "auxiliary", "extended", "reference")
ROLE_STYLES = {
    "primary":    ("#1B4F72", "-", 1.65),
    "secondary":  ("#B03A2E", "--", 1.25),
    "comparison": ("#1E8449", "-.", 1.3),
    "auxiliary":  ("#B7950B", ":", 1.3),
    "extended":   ("#5B2C6F", (0, (5, 2, 1, 2, 1, 2)), 1.25),
    "reference":  ("#374151", "--", 1.0),
    "zero":       ("#7F8C8D", ":", 0.9),
}
STYLE_B = {
    "font.family": "sans-serif",
    "font.sans-serif": FONTS,
    "mathtext.fontset": "dejavusans",
    "axes.unicode_minus": False,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "axes.edgecolor": "#1A1A1A",
    "axes.linewidth": 0.85,
    "axes.grid": True,
    "axes.axisbelow": True,
    "grid.color": "#CBD5E1",
    "grid.linestyle": ":",
    "grid.linewidth": 0.65,
    "grid.alpha": 0.45,
    "xtick.direction": "in",
    "ytick.direction": "in",
    "xtick.top": True,
    "ytick.right": True,
    "xtick.major.width": 0.8,
    "ytick.major.width": 0.8,
    "xtick.major.size": 3.5,
    "ytick.major.size": 3.5,
    "xtick.labelsize": 9.2,
    "ytick.labelsize": 9.2,
    "axes.labelsize": 10.0,
    "axes.titlesize": 10.2,
    "axes.titleweight": "normal",
    "axes.titlepad": 5.5,
    "legend.fontsize": 8.6,
    "legend.frameon": True,
    "legend.facecolor": "white",
    "legend.edgecolor": "#CCCCCC",
    "legend.framealpha": 0.92,
    "legend.borderpad": 0.35,
    "legend.handlelength": 1.9,
    "legend.loc": "best",
    "path.simplify": False,
    "svg.fonttype": "path",
}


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


def draw_series(axis, panel, series, x, values, gaps, appearance, period, style_override):
    color, linestyle, linewidth = appearance
    label = series.get("label", series["column"])
    state = panel.get("kind") == "state"
    style = style_override if not state else None
    if style is None:
        default = "step" if state else "line"
        style = series.get("style", "points" if series.get("points", False) else panel.get("style", default))
    if style not in (*TRACE_STYLES, "step"):
        raise ValueError(f"unsupported drawing style for {label!r}: {style}")
    if style == "points":
        marker = {"-": ".", "--": "x", "-.": "+", ":": "^"}.get(linestyle, "s")
        axis.scatter(x, values, s=8, marker=marker, color=color, label=label, linewidths=0.7, zorder=3)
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
    valid = [math.isfinite(position) and math.isfinite(value) for position, value in zip(x_line, y_line)]
    marker_indices = [index for index, present in enumerate(valid) if present
                      and (index == 0 or not valid[index - 1])
                      and (index == len(valid) - 1 or not valid[index + 1])]
    axis.plot(x_line, y_line, color=color, label=label, linewidth=linewidth, linestyle=linestyle,
              drawstyle="steps-post" if style == "step" else "default",
              marker=".", markersize=4, markevery=marker_indices, zorder=3)
    if style == "line_points":
        axis.scatter(x, values, s=7, color=color, zorder=4)
    if wraps:
        axis.scatter([x[index] for index in wraps], [values[index] for index in wraps],
                     s=15, facecolors="white", edgecolors=color, linewidths=0.9, zorder=4)


def quantity_label(config):
    label, unit = config["label"], config.get("unit")
    return f"{label} ({unit})" if unit else label


def draw_panel(axis, panel, channels, x, gaps, boundaries, scale, style_override):
    from matplotlib.ticker import MaxNLocator, MultipleLocator

    kind = panel.get("kind", "continuous")
    label = panel["label"]
    axis.set_ylabel(quantity_label(panel))
    axis.margins(y=0.09)
    if "baseline" in panel or kind == "residual":
        color, linestyle, width = ROLE_STYLES["zero"]
        baseline = 0 if kind == "residual" else finite(panel["baseline"])
        axis.axhline(baseline, color=color, linestyle=linestyle, linewidth=width, zorder=2)

    period = None
    if kind == "wrapped":
        period = finite(panel["period"])
        if period <= 0 or panel.get("wrap", "vertical") not in {"vertical", "break"}:
            raise ValueError("wrapped panel requires a positive period and vertical or break mode")
        origin = finite(panel.get("origin", 0))
        labels = ["0", "π", "2π"] if origin == 0 and math.isclose(period, math.tau) and panel.get("unit") == "rad" else None
        axis.set_yticks([origin, origin + period / 2, origin + period], labels)
    if kind == "trajectory":
        axis.set_xlabel(quantity_label(panel["x_axis"]))
        axis.set_aspect("equal", adjustable="datalim")
    else:
        color, linestyle, width = ROLE_STYLES["reference"]
        for boundary in boundaries:
            axis.axvline(boundary / scale, color=color, linestyle=linestyle, linewidth=width, zorder=2)

    series_list = panel["series"]
    right_series = [series for series in series_list if series.get("axis") == "right"]
    right_axis = None
    if right_series or "right_axis" in panel:
        if len(right_series) != 1 or len(series_list) < 2 or "right_axis" not in panel or kind not in {"continuous", "line", "comparison", "noise"}:
            raise ValueError("a dual-axis panel requires a left series, one right series and a right_axis label on a time panel")
        right_axis = axis.twinx()
        right_axis.grid(False)
        right_axis.set_ylabel(quantity_label(panel["right_axis"]))
        right_axis.margins(y=0.09)
        for spine in right_axis.spines.values():
            spine.set_visible(False)
        axis.tick_params(axis="y", right=False)

    data_index = 0
    for series in series_list:
        role = series.get("role", DATA_ROLES[data_index % len(DATA_ROLES)])
        if role == "trend":
            role = "secondary"
        appearance = ROLE_STYLES[role]
        if series.get("role") not in {"reference", "zero"}:
            data_index += 1
        if series.get("axis", "left") not in {"left", "right"}:
            raise ValueError("series axis must be left or right")
        target = right_axis if series in right_series else axis
        if target is right_axis:
            right_axis.tick_params(axis="y", colors=appearance[0])
            right_axis.yaxis.label.set_color(appearance[0])
        positions = channels[series["x_column"]] if kind == "trajectory" else x
        draw_series(target, panel, series, positions, channels[series["column"]], gaps, appearance, period, style_override)

    if kind in {"state", "residual"}:
        values = (value for series in series_list for value in channels[series["column"]] if math.isfinite(value))
        if kind == "residual":
            peak = max(map(abs, values), default=0)
            bound = max(1, math.ceil(peak * 1.05))
            if "ylim" in panel:
                lo, hi = window_bounds(panel["ylim"])
                if lo != -hi or not hi.is_integer():
                    raise ValueError("residual ylim must have symmetric integer endpoints")
                bound = int(hi)
            axis.set_ylim(-bound, bound)
            axis.yaxis.set_major_locator(MultipleLocator(max(1, math.ceil(bound / 2))))
        elif panel.get("binary", False):
            if any(value not in {0, 1} for value in values):
                raise ValueError(f"binary panel {label!r} requires values of 0 or 1")
            axis.set_ylim(-0.2, 1.2)
            axis.set_yticks([0, 1])
        else:
            axis.yaxis.set_major_locator(MaxNLocator(nbins=3, integer=True))
    if "ylim" in panel and kind != "residual":
        axis.set_ylim(*window_bounds(panel["ylim"]))

    if len(series_list) > 1 or series_list[0].get("label"):
        handles, labels = axis.get_legend_handles_labels()
        if right_axis is not None:
            right_handles, right_labels = right_axis.get_legend_handles_labels()
            right_axis.legend(handles + right_handles, labels + right_labels)
        else:
            axis.legend(handles, labels)


def save_bundle(figure, output, clock, times, channels, dpi, inputs):
    stem = output.with_suffix("") if output.suffix else output
    paths = [stem.with_name(stem.name + suffix) for suffix in (".png", ".svg", ".csv")]
    input_scale = TIME_SCALES[clock.get("unit", "s")]
    timestamps = [format(time / input_scale, ".8g") for time in times]
    if any(float(current) <= float(previous) for previous, current in zip(timestamps, timestamps[1:])):
        raise ValueError("8 significant digits merge adjacent timestamps; use elapsed time in the input capture")
    columns = {column: values for column, values in channels.items() if column != clock["column"]}

    stem.parent.mkdir(parents=True, exist_ok=True)
    staging = stem.with_name(f".{stem.name}.plot-lock")
    try:
        staging.mkdir()
    except FileExistsError as error:
        raise ValueError(f"output is busy or needs recovery: {staging}") from error

    keep_staging = False
    try:
        for path in paths:
            if any(path.resolve() == source.resolve() or (path.exists() and path.samefile(source)) for source in inputs):
                raise ValueError(f"figure output would overwrite an input: {path}")
            if path.is_symlink() or (path.exists() and not path.is_file()):
                raise ValueError(f"figure output is not a regular file: {path}")
        png, svg, data = [staging / path.name for path in paths]
        figure.savefig(png, dpi=dpi)
        figure.savefig(svg)
        with data.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow([clock["column"], *columns])
            for timestamp, *row in zip(timestamps, *columns.values()):
                writer.writerow([timestamp, *(format(value, ".8g") if math.isfinite(value) else "" for value in row)])

        backups = {}
        for path in paths:
            if path.exists():
                backups[path] = staging / f"{path.name}.bak"
                copyfile(path, backups[path])
        outputs = list(zip((png, svg, data), paths))
        keep_staging = True
        try:
            for staged, path in outputs:
                staged.replace(path)
        except BaseException:
            rollback_errors = []
            for staged, path in reversed(outputs):
                # A successful replace consumed the staged file, even if interrupted immediately after it.
                if staged.exists():
                    continue
                try:
                    if path in backups:
                        backups[path].replace(path)
                    else:
                        path.unlink(missing_ok=True)
                except OSError as error:
                    rollback_errors.append(str(error))
            if rollback_errors:
                raise OSError(f"could not restore all outputs, recovery files kept in {staging}: {', '.join(rollback_errors)}")
            keep_staging = False
            raise
        keep_staging = False
    finally:
        if not keep_staging:
            rmtree(staging)


def render(config, csv_path, output, window, font, capture=None, style_override=None, inputs=()):
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import font_manager, pyplot as plt

    panels = config["panels"]
    if not panels or any(not panel["series"] or panel.get("kind", "continuous") not in KINDS for panel in panels):
        raise ValueError("each plot requires one or more panels with a supported kind and at least one series")
    frequency=config.get('frequency')
    if frequency is not None:
        if (capture is not None or 'time' in config or window or 'events' in config or 'time_unit' in config
                or frequency.get('scale','linear') not in ('linear','log')):
            raise ValueError('frequency view needs an independent ascending Hz column')
        clock=dict(column=frequency['column'],label=frequency.get('label','Frequency'))
    else:
        clock = capture["time"] if capture is not None else config["time"]
    if capture is not None and "time" in config and config["time"] != clock:
        raise ValueError("capture and view declare different time settings")
    columns = {}
    for panel in panels:
        for series in panel["series"]:
            if panel.get("kind") == "trajectory":
                columns[series["x_column"]] = None
            columns[series["column"]] = None
    required = capture.get("required_columns", []) if capture is not None else []
    times, channels = read_capture(csv_path, clock, dict.fromkeys([*columns, *required]))
    if capture is not None:
        # Keep validating the capture record; the coverage CLI emits the full report.
        capture_coverage(capture, times, channels)
    channels = {column: channels[column] for column in columns}
    limit = gap_limit(clock)
    marks = event_marks(config, times, channels, gap_indices(times, limit))
    lo, hi = window_bounds(window) if window is not None else (times[0], times[-1])
    first, stop = bisect_left(times, lo), bisect_right(times, hi)
    if first == stop:
        raise ValueError("no samples in the requested window")
    times = times[first:stop]
    channels = {column: values[first:stop] for column, values in channels.items()}
    gaps = gap_indices(times, limit)
    boundaries = sorted({point for start, end, _ in marks for point in (start, end) if lo <= point <= hi})
    span = hi - lo
    unit = config.get("time_unit", "µs" if span < 0.001 else "ms" if span < 1 else "s")
    scale = TIME_SCALES[unit]
    if frequency is not None:
        if lo<0 or lo==hi or (frequency.get('scale')=='log' and lo==0):
            raise ValueError('frequency span must be positive and log scale excludes DC')
        unit,scale='Hz',1
    x = [time / scale for time in times]

    dpi = config.get("dpi", 240)
    if dpi not in {240, 300}:
        raise ValueError("dpi must be 240 or 300")
    layout = config.get("layout", "2x2" if len(panels) == 4 else "stack")
    if layout == "2x2" and len(panels) == 4:
        rows, cols = 2, 2
        sizes = {"figsize": (11.4, 6.6)}
    elif layout == "stack":
        rows, cols = len(panels), 1
        heights = [0.75 if panel.get("kind") == "state" else 1.4 for panel in panels]
        sizes = {"figsize": (11.4, max(3.1, 2 * sum(heights) + 0.65)), "height_ratios": heights}
    else:
        raise ValueError("layout must be stack or 2x2 with exactly four panels")

    style = dict(STYLE_B)
    if font:
        font_manager.fontManager.addfont(str(font))
        style["font.sans-serif"] = [font_manager.FontProperties(fname=font).get_name(), *FONTS]
    with plt.rc_context():
        plt.rcdefaults()
        plt.rcParams.update(style)
        figure, axes = plt.subplots(rows, cols, dpi=dpi, squeeze=False, **sizes)
        try:
            time_axis = None
            for index, (axis, panel) in enumerate(zip(axes.flat, panels)):
                number = chr(ord("a") + index) if index < 26 else str(index + 1)
                axis.set_title(f"({number}) {panel.get('title', panel['label'])}")
                draw_panel(axis, panel, channels, x, gaps, boundaries, scale, style_override)
                if panel.get("kind") != "trajectory":
                    if frequency is not None and frequency.get('scale')=='log':
                        axis.set_xscale('log')
                    if time_axis is None:
                        time_axis = axis
                    else:
                        axis.sharex(time_axis)
                    axis.set_xlim(lo / scale, hi / scale)
                    axis.set_xlabel(f"{clock.get('label', 'Time')} ({unit})")
            figure.tight_layout()
            save_bundle(figure, output, clock, times, channels, dpi, (csv_path, *inputs))
        finally:
            plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="timestamped CSV, UTF-8")
    parser.add_argument("config", type=Path, help="waveform view configuration, JSON")
    parser.add_argument("output", type=Path, help="shared output stem; .png and .svg suffixes also accepted")
    parser.add_argument("--capture", dest="capture_record", type=Path, help="capture record JSON")
    parser.add_argument("--style", choices=TRACE_STYLES, help="override the drawing style for non-state panels")
    parser.add_argument("--window", nargs=2, type=float, metavar=("START_S", "END_S"))
    parser.add_argument("--font", type=Path, help="local font file for labels")
    args = parser.parse_args()
    if args.output.suffix.lower() not in {"", ".png", ".svg"}:
        parser.error("output must be a stem or a path ending in .png or .svg")
    try:
        config = json.loads(args.config.read_text(encoding="utf-8-sig"))
        capture = json.loads(args.capture_record.read_text(encoding="utf-8-sig")) if args.capture_record else None
        inputs = tuple(path for path in (args.config, args.capture_record, args.font) if path is not None)
        render(config, args.capture, args.output, args.window, args.font, capture=capture, style_override=args.style, inputs=inputs)
    except ModuleNotFoundError as error:
        if error.name != "matplotlib":
            raise
        parser.error("Matplotlib is required for rendering")
    except (KeyError, TypeError, ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
