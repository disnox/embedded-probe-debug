"""Locate ARM and RV32 executables and inspect writable objects (scalars, structs, arrays, unions, enums) offline."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
import os
from pathlib import Path
import re

if __package__:
    from . import trace_io as io, watch
else:
    import trace_io as io
    import watch


MAX_SIZE = 64 * 1024**2
MAX_ARRAY_EXPAND = 16
MAX_DEPTH = 12
MACHINES = {40: "EM_ARM", 243: "EM_RISCV"}
QUALIFIERS = {"DW_TAG_volatile_type", "DW_TAG_const_type", "DW_TAG_typedef", "DW_TAG_restrict_type"}

_SCALAR_MAP = {
    (4, 4): "f32",  # DW_ATE_float
    (2, 1): "u8",   # DW_ATE_boolean
    (5, 1): "i8",   # DW_ATE_signed
    (6, 1): "i8",   # DW_ATE_signed_char
    (5, 2): "i16",
    (5, 4): "i32",
    (7, 1): "u8",   # DW_ATE_unsigned
    (8, 1): "u8",   # DW_ATE_unsigned_char
    (7, 2): "u16",
    (7, 4): "u32",
}


def scan(root):
    root = root.resolve(strict=True)
    io.require(root.is_dir(), "expected a project directory")
    files = []
    for folder, dirs, names in os.walk(root):
        base = Path(folder)
        dirs[:] = [s for s in dirs if s not in {".git", ".venv", "node_modules"} and (base / s).resolve() == base / s]
        for name in names:
            path = base / name
            if path.suffix.lower() not in {".elf", ".axf", ".out"} or path.is_symlink() or not path.is_file():
                continue
            with path.open("rb") as stream:
                head = stream.read(20)
            machine = MACHINES.get(int.from_bytes(head[18:20], "little"))
            if len(head) < 20 or head[:6] != b"\x7fELF\x01\x01" or head[16:18] != b"\x02\x00" or not machine:
                continue
            stamp = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="microseconds")
            files.append({"path": path.relative_to(root).as_posix(), "modified_utc": stamp, "machine": machine})
    return sorted(files, key=lambda v: v["modified_utc"], reverse=True)


def type_die(die):
    for _ in range(24):
        if "DW_AT_type" not in die.attributes:
            return None
        die = die.get_DIE_from_attribute("DW_AT_type")
        if die.tag not in QUALIFIERS:
            return die
    return None


def _read_uleb128(buf, pos):
    val = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val
        shift += 7
    return None


def _member_offset(loc_attr):
    if loc_attr is None:
        return None
    constants = {
        "DW_FORM_data1", "DW_FORM_data2", "DW_FORM_data4", "DW_FORM_data8",
        "DW_FORM_udata", "DW_FORM_sdata", "DW_FORM_implicit_const",
    }
    if loc_attr.form in constants:
        return int(loc_attr.value)
    if loc_attr.form in {"DW_FORM_exprloc", "DW_FORM_block1", "DW_FORM_block"}:
        expr = bytes(loc_attr.value)
        if len(expr) >= 2 and expr[0] == 0x23:  # DW_OP_plus_uconst
            return _read_uleb128(expr, 1)
    return None


def _array_dims(array_die):
    dims = []
    for child in array_die.iter_children():
        if child.tag != "DW_TAG_subrange_type":
            continue
        attrs = child.attributes
        if "DW_AT_count" in attrs and isinstance(attrs["DW_AT_count"].value, int):
            count = attrs["DW_AT_count"].value
        elif "DW_AT_upper_bound" in attrs and isinstance(attrs["DW_AT_upper_bound"].value, int):
            count = attrs["DW_AT_upper_bound"].value + 1
        else:
            return None
        if count <= 0:
            return None
        dims.append(count)
    return dims or None


def die_byte_size(die, depth=0):
    if die is None or depth > MAX_DEPTH + 4:
        return None
    width = die.attributes.get("DW_AT_byte_size")
    if width is not None and isinstance(width.value, int) and width.value > 0:
        return width.value
    if die.tag == "DW_TAG_array_type":
        dims = _array_dims(die)
        elem = type_die(die)
        esize = die_byte_size(elem, depth + 1)
        if dims and esize:
            total = esize
            for d in dims:
                total *= d
            return total
    return None


def _scalar_kind(die, size):
    if die.tag == "DW_TAG_base_type":
        enc = die.attributes.get("DW_AT_encoding")
        if enc is not None:
            return _SCALAR_MAP.get((enc.value, size))
    if die.tag == "DW_TAG_enumeration_type":
        if size in (1, 2, 4):
            underlying = type_die(die)
            if underlying is not None and underlying.tag == "DW_TAG_base_type":
                enc = underlying.attributes.get("DW_AT_encoding")
                if enc is not None:
                    mapped = _SCALAR_MAP.get((enc.value, size))
                    if mapped:
                        return mapped
            return {1: "u8", 2: "u16", 4: "u32"}[size]
    return None


def layout(owner, size, path="", offset=0, depth=0):
    """Yield fixed, naturally aligned scalar fields (1/2/4-byte) across structs, arrays, and unions."""
    if owner is None or depth > MAX_DEPTH or not size or size <= 0:
        return
    actual_size = die_byte_size(owner, depth)
    if actual_size != size:
        return

    kind = _scalar_kind(owner, size)
    if kind is not None:
        if offset % size == 0:
            yield path, offset, kind
        return

    if owner.tag == "DW_TAG_array_type":
        dims = _array_dims(owner)
        elem = type_die(owner)
        esize = die_byte_size(elem, depth + 1)
        if not dims or not esize:
            return
        # Flatten multi-dim arrays recursively via leading dimension
        if len(dims) == 1:
            count = dims[0]
            if count * esize != size:
                return
            for i in range(min(count, MAX_ARRAY_EXPAND)):
                yield from layout(elem, esize, f"{path}[{i}]", offset + i * esize, depth + 1)
        else:
            stride = esize
            for d in dims[1:]:
                stride *= d
            if dims[0] * stride != size:
                return
            for i in range(min(dims[0], MAX_ARRAY_EXPAND)):
                # Only expand second dimension up to MAX_ARRAY_EXPAND as well
                if len(dims) == 2:
                    for j in range(min(dims[1], MAX_ARRAY_EXPAND)):
                        yield from layout(elem, esize, f"{path}[{i}][{j}]", offset + i * stride + j * esize, depth + 1)
        return

    if owner.tag in ("DW_TAG_structure_type", "DW_TAG_union_type"):
        for member in owner.iter_children():
            if member.tag != "DW_TAG_member":
                continue
            attrs = member.attributes
            if "DW_AT_bit_size" in attrs:
                continue
            name = attrs.get("DW_AT_name")
            mem_off = 0 if owner.tag == "DW_TAG_union_type" else _member_offset(attrs.get("DW_AT_data_member_location"))
            if mem_off is None:
                continue
            child = type_die(member)
            length = die_byte_size(child, depth + 1)
            if not length or not (0 <= mem_off and mem_off + length <= size):
                continue
            if name is None:
                # Anonymous nested struct/union member
                if child is not None and child.tag in ("DW_TAG_structure_type", "DW_TAG_union_type"):
                    yield from layout(child, length, path, offset + mem_off, depth + 1)
                continue
            field = name.value.decode("utf-8", "replace")
            if not re.fullmatch(r"[a-zA-Z_]\w*", field):
                continue
            yield from layout(child, length, f"{path}.{field}", offset + mem_off, depth + 1)


def hints(image, roots=None):
    if not image.has_dwarf_info(strict=True):
        return {}
    result = {}
    for cu in image.get_dwarf_info(follow_links=False).iter_CUs():
        name = cu.get_top_DIE().attributes.get("DW_AT_name")
        source = name.value.decode("utf-8", "replace").replace("\\", "/").split("/")[-1] if name else ""
        for die in cu.iter_DIEs():
            if die.tag != "DW_TAG_variable":
                continue
            attrs = die.attributes
            loc = attrs.get("DW_AT_location")
            if not loc or loc.form not in {"DW_FORM_exprloc", "DW_FORM_block1", "DW_FORM_block"}:
                continue
            expr = bytes(loc.value)
            if len(expr) != 5 or expr[0] != 3:
                continue
            decl = die.get_DIE_from_attribute("DW_AT_specification") if "DW_AT_specification" in attrs else die
            if decl.tag != "DW_TAG_variable":
                continue
            key = (
                attrs.get("DW_AT_linkage_name")
                or decl.attributes.get("DW_AT_linkage_name")
                or attrs.get("DW_AT_name")
                or decl.attributes.get("DW_AT_name")
            )
            if not key:
                continue
            identity = (int.from_bytes(expr[1:], "little"), key.value.decode("utf-8", "replace"))
            if roots is not None and identity[1] not in roots:
                continue
            if identity in result:
                result[identity] = (None, "", {})
                continue
            owner = type_die(die if "DW_AT_type" in attrs else decl)
            size = die_byte_size(owner)
            words = {}
            for suffix, offset, kind in layout(owner, size):
                if suffix in words:
                    continue
                words[suffix] = (offset, kind)
            result[identity] = (size, source, words)
    return result


def _is_writable_ram_section(sec, lo, hi):
    if sec["sh_type"] not in ("SHT_PROGBITS", "SHT_NOBITS") or not sec["sh_size"]:
        return False
    flags = sec["sh_flags"]
    if flags & 0x400:  # SHF_TLS
        return False
    in_ram = lo <= sec["sh_addr"] and sec["sh_addr"] + sec["sh_size"] <= hi
    # Standard writable allocated section (allows SHF_EXECINSTR when .ramfunc shares .data),
    # or explicitly named .data/.ramb_data inside approved SRAM.
    if flags & 0x403 == 3:
        return True
    return in_ram and bool(flags & 0x2) and sec.name in (".data", ".ramb_data")


def catalog(elf, bounds=None):
    from elftools.elf.elffile import ELFFile

    io.require(elf.stat().st_size <= MAX_SIZE, "ELF exceeds 64 MiB")
    raw = elf.read_bytes()
    image = ELFFile(BytesIO(raw))
    machine = image["e_machine"]
    io.require(
        image.elfclass == 32 and image.little_endian and machine in MACHINES.values() and image["e_type"] == "ET_EXEC",
        "expected linked little-endian ARM or RISC-V ELF32",
    )
    tables = [s for s in image.iter_sections() if s.name == ".symtab"]
    io.require(
        len(tables) == 1 and tables[0]["sh_type"] == "SHT_SYMTAB" and tables[0]["sh_entsize"] == 16 and tables[0].num_symbols() <= 350000,
        "missing or invalid .symtab",
    )
    if machine == "EM_ARM":
        if bounds is None:
            bounds = ["0x20000000", "0x40000000"]
        lo, hi = watch.sram_window(bounds)
    elif bounds is not None:
        io.require(
            isinstance(bounds, (list, tuple)) and len(bounds) == 2 and all(isinstance(x, str) for x in bounds),
            "expected two address strings",
        )
        lo, hi = (int(x, 0) for x in bounds)
        io.require(0 <= lo < hi <= 2**32, "expected ordered RV32 RAM bounds, end exclusive")
    else:
        lo, hi = 0, 2**32

    objects, names = [], Counter()
    sections = list(image.iter_sections())
    for symbol in tables[0].iter_symbols():
        names[symbol.name] += 1
        idx = symbol["st_shndx"]
        if not isinstance(idx, int) or symbol["st_info"]["type"] != "STT_OBJECT":
            continue
        addr = symbol["st_value"]
        objects.append((addr, addr + max(1, symbol["st_size"]), idx, symbol.name))
    objects.sort()
    known = hints(image)
    candidates = []
    far = 0
    for index, (addr, end, idx, name) in enumerate(objects):
        overlaps = far > addr or (index + 1 < len(objects) and objects[index + 1][0] < end)
        far = max(far, end)
        if overlaps or names[name] != 1 or not (0 < idx < len(sections)) or not (lo <= addr < end <= hi):
            continue
        sec = sections[idx]
        if not (
            _is_writable_ram_section(sec, lo, hi)
            and sec["sh_addr"] <= addr < end <= sec["sh_addr"] + sec["sh_size"] <= 2**32
        ):
            continue
        if name in ("time_ms", "time_us"):
            continue
        try:
            io.names_ok([name])
        except ValueError:
            continue
        if (addr, name) in known:
            size, source, words = known[(addr, name)]
        else:
            if addr % 4 or end - addr != 4:
                continue
            size, source, words = 4, "", {"": (0, "")}
        if size != end - addr:
            continue
        for suffix, (offset, kind) in words.items():
            full_name = name + suffix
            if suffix and names[full_name]:
                continue
            w = watch.WIDTHS.get(kind, 4)
            if (addr + offset) % w != 0:
                continue
            candidates.append(dict(name=full_name, addr=addr + offset, end=addr + offset + w, type=kind, origin=source))

    writable = [
        {"section": s.name, "start": hex(s["sh_addr"]), "end_exclusive": hex(s["sh_addr"] + s["sh_size"])}
        for s in sections
        if _is_writable_ram_section(s, lo, hi)
    ]
    return dict(
        name=elf.name,
        hash=sha256(raw).hexdigest(),
        vars=candidates,
        sram=bounds,
        machine=machine,
        writable_sections=writable,
        dwarf=image.has_dwarf_info(strict=True),
    )


def lookup(elf, query="", bounds=None):
    info = catalog(elf, bounds)
    key = query.casefold()
    return {
        "elf": info["name"],
        "elf_sha256": info["hash"],
        "sram": info["sram"],
        "machine": info["machine"],
        "writable_sections": info["writable_sections"],
        "dwarf": info["dwarf"],
        "symbols": [
            {
                "name": v["name"],
                "address": f"0x{v['addr']:08x}",
                "type": v["type"] or None,
                "source": v["origin"] or None,
            }
            for v in info["vars"]
            if key in v["name"].casefold() or key in v["origin"].casefold()
        ],
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cmd = cli.add_subparsers(dest="cmd", required=True)
    cmd.add_parser("scan").add_argument("root", type=Path)
    symbols = cmd.add_parser("list")
    symbols.add_argument("elf", type=Path)
    symbols.add_argument("--sram", nargs=2, metavar=("START", "END"))
    symbols.add_argument("--query", default="", help="part of the symbol or compilation unit name")
    args = cli.parse_args()
    try:
        if args.cmd == "scan":
            result = scan(args.root)
        else:
            result = lookup(args.elf, args.query, args.sram)
        print(io.encode(result, 2))
    except Exception as exc:
        cli.error(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
