"""Plan fixed SRAM watches from ELF, sample through an existing local OpenOCD Tcl session, or audit readback."""

import argparse
import csv
import math
import os
import re
import socket
import struct
import time
from pathlib import Path

if __package__:
    from . import trace_io as io
    from .waveform_capture import raw_digest
else:
    import trace_io as io
    from waveform_capture import raw_digest


TYPES = {"u8": "B", "i8": "b", "u16": "H", "i16": "h", "u32": "I", "i32": "i", "f32": "f"}
WIDTHS = {"u8": 1, "i8": 1, "u16": 2, "i16": 2, "u32": 4, "i32": 4, "f32": 4}


def sram_window(bounds):
    io.require(
        isinstance(bounds, (list, tuple)) and len(bounds) == 2
        and all(isinstance(x, str) for x in bounds),
        "expected two SRAM address strings",
    )
    lo, hi = (int(x, 0) for x in bounds)
    io.require(0x10000000 <= lo < hi <= 0x40000000, "expected Cortex-M SRAM window, end exclusive")
    return lo, hi


def field_order(plan):
    """Use the reviewed column order even if a JSON tool sorted the field map."""
    fields = plan.get("fields")
    io.require(isinstance(fields, dict), "expected field map")
    order = plan.get("field_order", list(fields))  # Older in-memory callers only have fields.
    io.names_ok(order)
    io.require(set(order) == set(fields), "field_order must list every field exactly once")
    return order


def resolve(elf, profile, *, hpm=False):
    from elftools.common.exceptions import ELFError

    try:
        return resolve_elf(elf, profile, hpm=hpm)
    except ELFError as exc:
        raise ValueError(f"invalid ELF: {exc}") from exc


def resolve_elf(elf, profile, *, hpm=False):
    from elftools.elf.elffile import ELFFile

    fields = profile.get("symbols")
    io.require(isinstance(fields, dict), "expected symbol map")
    io.names_ok(list(fields))
    for name, kind in fields.items():
        io.require(name not in ("time_ms", "time_us"), f"reserved time column: {name}")
        io.require(isinstance(kind, str) and kind in TYPES, f"{name}: use u8, i8, u16, i16, u32, i32 or f32")
    if hpm:
        if __package__:
            from . import hpm_sba
        else:
            import hpm_sba
        lo, hi = hpm_sba.data_window(profile)
    else:
        lo, hi = sram_window(profile.get("sram"))
    digest = raw_digest(elf)
    found = {}
    with elf.open("rb") as src:
        image = ELFFile(src)
        io.require(
            image.elfclass == 32 and image["e_machine"] == ("EM_RISCV" if hpm else "EM_ARM")
            and image.little_endian and image["e_type"] == "ET_EXEC",
            "expected linked little-endian RV32 executable" if hpm else "expected linked little-endian 32-bit ARM executable",
        )
        length = os.fstat(src.fileno()).st_size
        count = image.num_sections()
        io.require(
            image["e_shentsize"] == 40 and image["e_shoff"] + count * 40 <= length,
            "invalid ELF32 section table",
        )
        tables = [s for s in image.iter_sections() if s.name == ".symtab"]
        io.require(len(tables) == 1, "missing or ambiguous symbol table")
        table = tables[0]
        io.require(
            table["sh_type"] == "SHT_SYMTAB" and table["sh_entsize"] == 16
            and table["sh_size"] % 16 == 0 and table["sh_offset"] + table["sh_size"] <= length,
            "invalid ELF32 symbol table",
        )
        # A unique name can still refer to bytes owned by another ELF object.
        roots = {re.split(r"[.\[]", name, maxsplit=1)[0] for name in fields}
        matches = {name: [] for name in roots | set(fields)}
        objects = []
        for symbol in table.iter_symbols():
            if symbol.name in matches:
                matches[symbol.name].append(symbol)
            if symbol["st_info"]["type"] == "STT_OBJECT" and isinstance(symbol["st_shndx"], int):
                start = symbol["st_value"]
                end = start + max(1, symbol["st_size"])
                if start < hi and end > lo:
                    objects.append((start, end, symbol.name))
        if __package__:
            from .elf_symbols import hints
        else:
            from elf_symbols import hints
        known = hints(image, roots)
        extras = {"identity": hpm_sba.fingerprint(image)} if hpm else {}
        for name, kind in fields.items():
            root = re.split(r"[.\[]", name, maxsplit=1)[0]
            suffix = name[len(root):]
            width = WIDTHS[kind]
            io.require(len(matches[root]) == 1 and (not suffix or not matches[name]),
                       f"{name}: missing or ambiguous symbol")
            symbol = matches[root][0]
            base = symbol["st_value"]
            if hpm:
                io.require((base, root) in known and width == 4, f"{name}: HPM requires a DWARF 32-bit word")
            # Plain four-byte globals remain usable with an explicit type when no DWARF is present.
            size, _, words = known.get((base, root), (width, "", {"": (0, kind)}) if not suffix and width == 4 else (None, "", {}))
            io.require(suffix in words and words[suffix][1] == kind,
                       f"{name}: missing DWARF member or incompatible type")
            address = base + words[suffix][0]
            section_index = symbol["st_shndx"]
            io.require(
                symbol["st_info"]["type"] == "STT_OBJECT"
                and symbol["st_size"] == size
                and isinstance(section_index, int) and 0 < section_index < count
                and address % width == 0
                and lo <= base <= address < address + width <= base + size <= hi,
                f"{name}: expected naturally aligned data object in approved SRAM",
            )
            section = image.get_section(section_index)
            section_end = section["sh_addr"] + section["sh_size"]
            in_ram = lo <= section["sh_addr"] and section_end <= hi
            writable_sec = (section["sh_flags"] & 0x403 == 3) or (
                not hpm and in_ram and bool(section["sh_flags"] & 0x2) and not (section["sh_flags"] & 0x400)
                and section.name in (".data", ".ramb_data")
            )
            io.require(
                section["sh_type"] in ("SHT_PROGBITS", "SHT_NOBITS")
                and writable_sec
                and section["sh_addr"] <= base and base + size <= section_end <= 2**32
                and (section["sh_type"] == "SHT_NOBITS" or section["sh_offset"] + section["sh_size"] <= length),
                f"{name}: not in allocated writable data section",
            )
            for start, end, other in objects:
                if other != root and start < base + size and end > base:
                    raise ValueError(f"{name}: address alias or overlap with {other!r}")
            found[name] = {"address": hex(address), "kind": kind, "width_bytes": width}
    io.require(raw_digest(elf) == digest, "ELF changed during resolution")
    for key in ("board", "session", "target"):
        io.require(isinstance(profile[key], str) and profile[key].strip(), f"missing {key}")
    return {
        "board": profile["board"],
        "session": profile["session"],
        "target": profile["target"],
        "elf_sha256": digest,
        "field_order": list(fields),
        "fields": found,
        "sram": list(profile["sram"]),
        **extras,
    }


def exchange(sock, command):
    sock.sendall(command.encode("ascii") + b"\x1a")
    result = bytearray()
    deadline = time.monotonic() + 2
    while True:
        chunk = sock.recv(256)
        io.require(
            chunk and len(result) + len(chunk) <= 1024 and time.monotonic() < deadline,
            "truncated or unexpected Tcl reply",
        )
        result.extend(chunk)
        if b"\x1a" in chunk:
            io.require(result[-1] == 26 and result.count(26) == 1, "unsolicited Tcl messages")
            return result[:-1].decode("ascii").strip()


def read_once(sock, plan):
    names = field_order(plan)
    io.require(exchange(sock, "target current") == plan["target"], "unexpected OpenOCD target")
    row = []
    for name in names:
        field = plan["fields"][name]
        # Only internal numeric addresses from the re-resolved ELF reach Tcl.
        addr = int(field["address"], 16)
        width = field.get("width_bytes", watch.WIDTHS[field["kind"]] if "watch" in globals() else WIDTHS[field["kind"]])
        word_addr = addr & ~3
        byte_off = addr & 3
        reply = exchange(sock, f"read_memory {word_addr:#x} 32 1")
        io.require(re.fullmatch(r"0x[0-9a-fA-F]{1,8}|[0-9]{1,10}", reply), "expected one 32-bit word")
        word = int(reply, 16 if reply.startswith("0x") else 10)
        raw_bytes = word.to_bytes(4, "little")[byte_off : byte_off + width]
        (value,) = struct.unpack("<" + TYPES[field["kind"]], raw_bytes)
        io.require(math.isfinite(value), "non-finite target value")
        row.append(value)
    io.require(exchange(sock, "target current") == plan["target"], "OpenOCD target changed")
    return row


def sample(sock, elf, plan, root, count, interval):
    names = field_order(plan)
    io.save(root / "plan.json", plan)
    status = {
        "state": "incomplete",
        "samples": 0,
        "requested": count,
        "period_s": interval,
        "clock": "host-monotonic",
        "started_unix_ns": time.time_ns(),
        "max_read_s": 0,
    }
    io.save(root / "status.json", status)
    identity = elf.stat()
    temp = root / "samples.csv.part"
    with temp.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["time_s", *names])
        start = next_read = refresh = time.monotonic()
        for i in range(count):
            delay = next_read - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            now = elf.stat()
            io.require(
                (identity.st_ino, identity.st_size, identity.st_mtime_ns)
                == (now.st_ino, now.st_size, now.st_mtime_ns),
                "ELF changed during sampling",
            )
            before = time.monotonic()
            values = read_once(sock, plan)
            end = time.monotonic()
            next_read = before + interval
            status["max_read_s"] = max(status["max_read_s"], end - before)
            writer.writerow([end - start, *values])
            stream.flush()
            status["samples"] += 1
            if i == 0 or end >= refresh or i + 1 == count:
                print(
                    io.encode({"t": end - start, "values": dict(zip(names, values))}),
                    flush=True,
                )
                refresh = end + 0.2
        os.fsync(stream.fileno())
    io.require(raw_digest(elf) == plan["elf_sha256"], "ELF changed during sampling")
    temp.rename(root / "samples.csv")
    status.update(state="sealed", raw_sha256=raw_digest(root / "samples.csv"), elapsed_s=end - start)
    io.save(root / "status.json", status)
    io.save(
        root / "profile.json",
        {
            "input": {"format": "csv"},
            "clock": status["clock"],
            "source": "OpenOCD · SRAM",
            "max_gap_s": interval * 1.5,
            "loss": "unknown",
        },
    )
    return status


def audit(change, receipt):
    """Review a project-provided change and independent readback. Never send a command."""
    keys = ("board", "session", "elf_sha256", "symbol", "operation_id")
    io.require(
        all(isinstance(change[k], str) and change[k].strip() for k in keys)
        and re.fullmatch("[0-9a-f]{64}", change["elf_sha256"]),
        "invalid change identity",
    )

    def number(obj, k):
        x = obj[k]
        io.require(type(x) in (float, int) and math.isfinite(x), "invalid readback or limit")
        return x

    lo, hi, target, before, tol = [
        number(change, k) for k in ("min", "max", "requested", "before", "abs_tol")
    ]
    io.require(
        lo <= target <= hi and lo <= before <= hi and 0 <= tol < abs(target - before),
        "invalid range or indistinguishable change",
    )
    if (
        not receipt
        or any(change[k] != receipt.get(k) for k in keys)
        or receipt.get("state") != "applied"
    ):
        return "unconfirmed"
    if "readback" not in receipt or "before" not in receipt:
        return "unconfirmed"
    readback = number(receipt, "readback")
    if abs(number(receipt, "before") - before) > tol or not (
        lo <= readback <= hi and abs(readback - target) <= tol
    ):
        return "mismatch"
    return "readback_matches"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd", required=True)
    for cmd in ("plan", "sample"):
        p = sub.add_parser(cmd)
        p.add_argument("elf", type=Path)
        p.add_argument("profile", type=Path)
        p.add_argument("--out", type=Path, required=True)
    p.add_argument("--plan", type=Path, required=True, help="reviewed plan for this exact session")
    p.add_argument("--port", type=int, required=True, help="existing local OpenOCD Tcl port")
    p.add_argument("--count", type=int, required=True)
    p.add_argument("--interval-ms", type=int, required=True)
    p = sub.add_parser("audit")
    p.add_argument("change", type=Path)
    p.add_argument("receipt", type=Path, nargs="?")
    args = cli.parse_args()
    try:
        if args.cmd == "audit":
            status = audit(io.load(args.change), io.load(args.receipt) if args.receipt else None)
            print(io.encode({"status": status}))
            return int(status != "readback_matches")
        plan = resolve(args.elf, io.load(args.profile))
        if args.cmd == "plan":
            with args.out.open("x", encoding="utf-8") as f:
                f.write(io.encode(plan, 2) + "\n")
            print(io.encode(plan))
        else:
            io.require(plan == io.load(args.plan), "plan or ELF changed; review again")
            io.require(
                1 <= args.port <= 65535
                and 1 <= args.count <= 100000
                and 1 <= args.interval_ms <= 60000,
                "invalid port, count or interval",
            )
            args.out.mkdir(parents=True, exist_ok=False)
            with socket.create_connection(("127.0.0.1", args.port), timeout=2) as sock:
                print(
                    io.encode(
                        sample(sock, args.elf, plan, args.out, args.count, args.interval_ms / 1000)
                    )
                )
        return 0
    except (
        OSError,
        ValueError,
        KeyError,
        ImportError,
        TypeError,
        AttributeError,
        OverflowError,
    ) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
