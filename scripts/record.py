"""Bounded raw byte recorder for a named UART or local file, with verifiable segments."""

import argparse
import hashlib
import os
import shutil
import time
from pathlib import Path

if __package__:
    from .trace_io import encode, load, positive, require, save
    from .waveform_capture import raw_digest
else:
    from trace_io import encode, load, positive, require, save
    from waveform_capture import raw_digest


def update(root, state):
    temp = root / "record.tmp"
    save(temp, state)
    temp.replace(root / "record.json")


def record(stream, root, source, *, budget, segment, duration, idle, reserve, live=False):
    positive(budget)
    positive(segment)
    positive(duration)
    positive(idle)
    require(
        reserve >= 0 and (budget + segment - 1) // segment <= 4096,
        "check disk reserve and segment count",
    )
    state = {
        "version": 1,
        "source": source,
        "clock": "host-monotonic",
        "started_unix_ns": time.time_ns(),
        "max_bytes": budget,
        "segment_bytes": segment,
        "duration_s": duration,
        "idle_s": idle,
        "segments": [],
        "bytes": 0,
        "status": "recording",
    }
    update(root, state)
    first = last = time.monotonic()
    total = hashlib.sha256()
    part = None

    def seal():
        nonlocal part
        part.flush()
        os.fsync(part.fileno())
        part.close()
        name = f"{len(state['segments']):05d}.bin"
        (root / "current.part").rename(root / name)
        state["segments"].append(
            {
                "file": name,
                "size": size,
                "sha256": section.hexdigest(),
                "first_s": opened - first,
                "last_s": last - first,
            }
        )
        part = None
        update(root, state)

    try:
        size = 0
        while True:
            now = time.monotonic()
            if state["bytes"] >= budget:
                reason = "byte_limit"
                break
            if now - first >= duration:
                reason = "duration"
                break
            # Sealing a segment can take longer than idle while bytes queue in the driver.
            waiting = stream.in_waiting if live else 0
            if live and not waiting and now - last >= idle:
                reason = "idle"
                break
            count = min(65536, segment - size, budget - state["bytes"])
            if shutil.disk_usage(root).free < reserve + count:
                reason = "disk_limit"
                break
            if live:
                count = min(count, max(1, waiting))
            chunk = stream.read(count)
            if not chunk:
                if live:
                    continue
                reason = "end_of_file"
                break
            last = time.monotonic()
            if part is None:
                part = (root / "current.part").open("xb")
                opened, section = last, hashlib.sha256()
            require(part.write(chunk) == len(chunk), "short write")
            total.update(chunk)
            section.update(chunk)
            size += len(chunk)
            state["bytes"] += len(chunk)
            if size == segment:
                seal()
                size = 0
        if part is not None:
            seal()
        state.update(status=reason, sha256=total.hexdigest(), elapsed_s=time.monotonic() - first)
        update(root, state)
        return state
    except (OSError, ValueError, KeyboardInterrupt) as exc:
        state.update(status="interrupted", error=type(exc).__name__)
        update(root, state)
        raise
    finally:
        if part is not None:
            part.close()


def verify(root, output=None):
    state = load(root / "record.json")
    require(
        state["version"] == 1
        and state["status"] in {"duration", "end_of_file", "idle", "disk_limit", "byte_limit"},
        "incomplete session; preserve partial data",
    )
    require(
        not (root / "current.part").exists() and not (root / "record.tmp").exists(), "unsealed tail"
    )
    files = []
    total, n, last = hashlib.sha256(), 0, 0
    for index, entry in enumerate(state["segments"]):
        require(entry["file"] == f"{index:05d}.bin", "unexpected segment order")
        path = root / entry["file"]
        require(
            not path.is_symlink() and path.is_file() and path.resolve().parent == root.resolve(),
            "invalid segment",
        )
        require(
            0 < entry["size"] == path.stat().st_size and raw_digest(path) == entry["sha256"],
            "changed segment",
        )
        require(last <= entry["first_s"] <= entry["last_s"], "non-monotonic receive times")
        last = entry["last_s"]
        n += entry["size"]
        with path.open("rb") as src:
            for chunk in iter(lambda: src.read(65536), b""):
                total.update(chunk)
        files.append(path)
    require(set(root.glob("*.bin")) == set(files), "unexpected segment")
    require(total.hexdigest() == state["sha256"] and n == state["bytes"], "stream digest mismatch")
    if output:
        require(
            n and output.resolve().parent != root.resolve(),
            "choose output outside the session; input must be nonempty",
        )
        with output.open("xb") as stream:
            for path in files:
                with path.open("rb") as src:
                    shutil.copyfileobj(src, stream, length=65536)
        require(raw_digest(output) == state["sha256"], "joined file changed; discard it")
    return {"status": state["status"], "bytes": n, "segments": len(files), "sha256": state["sha256"]}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd", required=True)
    check = sub.add_parser("verify")
    check.add_argument("session", type=Path)
    check.add_argument("--join", type=Path)
    run = sub.add_parser("start")
    choice = run.add_mutually_exclusive_group(required=True)
    choice.add_argument("--file", type=Path)
    choice.add_argument("--port", help="authorized physical serial port, receive only")
    run.add_argument("--baud", type=int)
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--seconds", type=float, required=True)
    run.add_argument("--idle", type=float, default=10.0)
    run.add_argument("--limit-mib", type=int, default=256)
    run.add_argument("--segment-mib", type=int, default=8)
    run.add_argument("--reserve-mib", type=int, default=128)
    args = cli.parse_args()
    try:
        if args.cmd == "verify":
            result = verify(args.session, args.join)
        else:
            mi = 1024**2
            require(
                args.reserve_mib >= 0 and positive(args.limit_mib) <= positive(args.segment_mib) * 4096,
                "invalid budget",
            )
            positive(args.seconds)
            positive(args.idle)
            if args.port is not None:
                import serial

                require(
                    args.port and "://" not in args.port and args.baud and args.baud > 0,
                    "specify local port and baud",
                )
                stream = serial.Serial(
                    port=None, baudrate=args.baud, timeout=min(0.1, args.idle, args.seconds)
                )
                stream.port = args.port
                stream.dtr = stream.rts = False
                source = {"port": args.port, "baud": args.baud, "format": "8N1"}
            else:
                require(args.file.is_file(), "expected regular file")
                source = {"file": args.file.name}
            args.out.mkdir(parents=True, exist_ok=False)
            with stream if args.port else args.file.open("rb") as src:
                state = record(
                    src,
                    args.out,
                    source,
                    budget=args.limit_mib * mi,
                    segment=args.segment_mib * mi,
                    duration=args.seconds,
                    idle=args.idle,
                    reserve=args.reserve_mib * mi,
                    live=bool(args.port),
                )
            result = {k: state[k] for k in ("bytes", "elapsed_s", "status", "sha256")}
        print(encode(result))
        return int(not result["bytes"] or result["status"] in ("disk_limit", "byte_limit", "idle"))
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        ImportError,
        AttributeError,
        OverflowError,
    ) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
