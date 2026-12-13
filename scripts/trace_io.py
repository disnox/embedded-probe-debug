"""Strict JSON, numeric and channel checks for the recorder and probe plans."""

import json
import math


def require(ok, message):
    if not ok:
        raise ValueError(message)


def positive(value):
    require(
        type(value) in (float, int) and math.isfinite(value) and value > 0, "positive number required"
    )
    return value


def load(path):
    def unique(pairs):
        obj = dict(pairs)
        require(len(obj) == len(pairs), "duplicate JSON key")
        return obj

    def invalid(value):
        raise ValueError("non-finite JSON number: " + value)

    return json.loads(
        path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid
    )


def encode(data, indent=None):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, indent=indent)


def save(path, data):
    path.write_text(encode(data, 2) + "\n", encoding="utf-8")


def names_ok(names):
    require(
        isinstance(names, list) and 1 <= len(names) <= 12 and len(set(names)) == len(names),
        "select 1–12 distinct channels",
    )
    for name in names:
        require(
            isinstance(name, str)
            and name.strip() == name
            and name
            and name != "time_s"
            and name.isprintable()
            and name[0] not in "=+-@",
            f"unsafe or reserved channel: {name!r}",
        )
