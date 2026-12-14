"""Dispatch explicit J-Link profiles. Hardware is opened only inside a reviewed session."""

import math
import re
import struct
from contextlib import contextmanager

if __package__:
    from . import watch, hpm_sba
    from .trace_io import require
else:
    import watch, hpm_sba
    from trace_io import require


def check_connection_settings(settings):
    serial, speed, target = (settings.get(k) for k in ("probe_sn", "speed_khz", "target"))
    require(type(serial) is int and 0 < serial < 2**32, "invalid probe_sn")
    require(type(speed) is int and 5 <= speed <= 12000, "invalid speed_khz")
    require(
        isinstance(target, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.+() /-]{0,126}", target),
        "invalid SEGGER device name",
    )


def plan_for(elf, profile):
    allowed = {"target", "board", "session", "sram", "symbols", "units", "probe_sn", "speed_khz"}
    hpm = isinstance(profile, dict) and profile.get('driver') == hpm_sba.DRIVER
    if hpm:
        allowed.update(('driver', 'initial_dmcontrol'))
    require(isinstance(profile, dict) and set(profile) <= allowed, "unknown profile field")
    check_connection_settings(profile)
    units = profile.get("units", {})
    require(isinstance(profile.get("symbols"), dict), "expected symbol map")
    require(
        isinstance(units, dict) and set(units) <= set(profile["symbols"])
        and all(isinstance(u, str) and len(u) <= 24 and u.isprintable() for u in units.values()),
        "invalid channel units",
    )
    plan = watch.resolve(elf, profile, hpm=hpm)
    plan.update(transport=hpm_sba.TRANSPORT if hpm else "J-Link SWD", probe_sn=profile["probe_sn"], speed_khz=profile["speed_khz"],
                units=dict(units))
    if hpm:
        plan.update(driver=hpm_sba.DRIVER, initial_dmcontrol=profile['initial_dmcontrol'])
        hpm_sba.words(plan, watch.field_order(plan))
    return plan


def blocks(plan):
    """Coalesce adjacent approved words, retaining their display indices."""
    lo, hi = watch.sram_window(plan["sram"]) if "sram" in plan else (0x20000000, 0x40000000)
    ordered = []
    for index, name in enumerate(watch.field_order(plan)):
        field = plan["fields"][name]
        require(isinstance(field, dict), f"{name}: invalid field")
        kind, address = field.get("kind"), field.get("address")
        require(isinstance(kind, str) and kind in watch.TYPES, f"{name}: invalid type")
        require(isinstance(address, str), f"{name}: invalid address")
        address = int(address, 16)
        width = field.get("width_bytes", 4)
        require(type(width) is int and width == 4 and address % 4 == 0 and lo <= address <= hi - 4,
                f"{name}: expected aligned four-byte word in approved SRAM")
        ordered.append((address, index, watch.TYPES[kind]))

    spans = []
    end = None
    for address, index, fmt in sorted(ordered):
        require(end is None or address >= end, "overlapping J-Link read addresses")
        if address != end:
            spans.append((address, []))
        spans[-1][1].append((index, fmt))
        end = address + 4
    return spans


def read_spans(plan):
    """Coalesce 32-bit aligned bus words covering 1/2/4-byte naturally aligned fields without unaligned reads."""
    lo, hi = watch.sram_window(plan["sram"]) if "sram" in plan else (0x10000000, 0x40000000)
    by_word = {}
    used_bytes = set()
    for index, name in enumerate(watch.field_order(plan)):
        field = plan["fields"][name]
        require(isinstance(field, dict), f"{name}: invalid field")
        kind, address = field.get("kind"), field.get("address")
        require(isinstance(kind, str) and kind in watch.TYPES, f"{name}: invalid type")
        require(isinstance(address, str), f"{name}: invalid address")
        addr = int(address, 16)
        width = field.get("width_bytes", watch.WIDTHS[kind])
        require(
            type(width) is int and width == watch.WIDTHS[kind] and addr % width == 0 and lo <= addr and addr + width <= hi,
            f"{name}: expected naturally aligned field in approved SRAM",
        )
        for b in range(addr, addr + width):
            require(b not in used_bytes, "overlapping J-Link read addresses")
            used_bytes.add(b)
        word_addr = addr & ~3
        require(lo <= word_addr and word_addr + 4 <= hi, f"{name}: enclosing 32-bit word outside approved SRAM")
        by_word.setdefault(word_addr, []).append((index, watch.TYPES[kind], addr & 3, width))

    spans = []
    end = None
    for word_addr in sorted(by_word):
        if word_addr != end:
            spans.append((word_addr, []))
        spans[-1][1].append(by_word[word_addr])
        end = word_addr + 4
    return spans


def flash_fingerprint(elf, max_words=16):
    """Extract read-only Flash anchor words (.vectors or first executable PROGBITS) from an ELF."""
    from elftools.elf.elffile import ELFFile

    with elf.open("rb") as stream:
        image = ELFFile(stream)
        target_sec = image.get_section_by_name(".vectors")
        if target_sec is None:
            for sec in image.iter_sections():
                if sec["sh_type"] == "SHT_PROGBITS" and (sec["sh_flags"] & 0x6) == 0x6 and sec["sh_size"] >= 16:
                    target_sec = sec
                    break
        require(target_sec is not None and target_sec["sh_size"] >= 16, "ELF missing Flash anchor section")
        addr = target_sec["sh_addr"]
        require(addr % 4 == 0, "Flash anchor section not 4-byte aligned")
        n_words = min(max_words, target_sec["sh_size"] // 4)
        raw = target_sec.data()[: n_words * 4]
        words = list(struct.unpack(f"<{n_words}I", raw))
        return addr, words


def verify_flash_match(link, elf):
    """Read-only check comparing live target Flash anchor words against the reviewed ELF before touching RAM."""
    addr, expected = flash_fingerprint(elf)
    actual = list(link.memory_read32(addr, len(expected)))
    check_running(link)
    require(
        actual == expected,
        f"target Flash at 0x{addr:08x} differs from ELF ({[hex(x) for x in actual[:4]]} != {[hex(x) for x in expected[:4]]})",
    )
    return {"flash_anchor_addr": hex(addr), "words_checked": len(expected), "matched": True}


def check_running(link):
    require(link.target_connected() is True and link.halted() is False,
            "target unavailable or halted; check board state")


@contextmanager
def reader(plan, backend=None, *, dll=None, receipt=None, verify_elf=None):
    check_connection_settings(plan)
    if plan.get('driver') == hpm_sba.DRIVER:
        with hpm_sba.session(plan, watch.field_order(plan), backend, dll, receipt) as read:
            yield read
        return
    require('driver' not in plan and plan.get('transport', 'J-Link SWD') == 'J-Link SWD',
            'invalid SWD transport or options')
    spans = read_spans(plan)
    count = len(plan["fields"])
    if backend is None:
        require("sram" in plan, "missing approved SRAM window")
        import pylink as backend

    def read(_elapsed):
        check_running(link)
        values = [None] * count
        for address, word_groups in spans:
            words = link.memory_read32(address, len(word_groups))
            require(isinstance(words, (list, tuple)) and len(words) == len(word_groups), "incomplete J-Link read")
            check_running(link)  # Stop before touching another span if the target was lost.
            for word, items in zip(words, word_groups, strict=True):
                require(type(word) is int and 0 <= word < 2**32, "invalid J-Link 32-bit word")
                raw4 = word.to_bytes(4, "little")
                for index, fmt, byte_off, width in items:
                    (value,) = struct.unpack("<" + fmt, raw4[byte_off : byte_off + width])
                    require(math.isfinite(value), "non-finite sample")
                    values[index] = value
        return values

    if dll is not None:
        link = backend.JLink(lib=backend.library.Library(dllpath=str(dll)))
    else:
        link = backend.JLink()
    try:
        link.open(serial_no=plan["probe_sn"])
        require(link.serial_number == plan["probe_sn"], "probe serial mismatch")
        link.disable_dialog_boxes()
        require(link.set_tif(backend.enums.JLinkInterfaces.SWD) is not False, "SWD selection failed")
        link.connect(plan["target"], speed=plan["speed_khz"])
        check_running(link)
        if verify_elf is not None:
            info = verify_flash_match(link, verify_elf)
            if isinstance(receipt, dict):
                receipt["flash_verify"] = info
        if 'snapshot' in plan:
            start, size = spans[0][0], plan['snapshot']['bytes']
            lo, hi = watch.sram_window(plan['sram'])
            require(lo<=start<start+size<=hi and size%4==0,'invalid ring span')

            def block(offset, length):
                require(0<=offset<offset+length<=size and offset%4==length%4==0,'outside snapshot')
                check_running(link)
                raw = link.memory_read32(start+offset, length//4)
                check_running(link)
                require(len(raw)==length//4,'short snapshot read')
                return struct.pack(f'<{len(raw)}I', *raw)
            read.block = block
        yield read
    finally:
        link.close()
