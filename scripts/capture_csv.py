"""CSV boundary for numeric capture data. No plotting or device access."""
import csv
import math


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
        missing = {clock["column"], *channels} - set(headers)
        if missing or len(set(headers)) != len(headers):
            raise ValueError(f"missing CSV columns: {sorted(missing)} or duplicate headers")
        for row in reader:
            try:
                timestamp = finite(row[clock["column"]]) * scale
                if times and timestamp <= times[-1]:
                    raise ValueError("timestamps must be strictly increasing")
                times.append(timestamp)
                for column in channels:
                    raw = row[column].strip()
                    channels[column].append(finite(raw) if raw else math.nan)
            except (AttributeError, ValueError) as error:
                raise ValueError(f"CSV line {reader.line_num}: {error}") from error
    if len(times) < 2:
        raise ValueError("the capture must contain at least two timestamped rows")
    return times, channels
