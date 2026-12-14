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


def check_running(link):
    require(link.target_connected() is True and link.halted() is False,
            "target unavailable or halted; check board state")


@contextmanager
def reader(plan, backend=None, *, dll=None, receipt=None):
    check_connection_settings(plan)
    if plan.get('driver') == hpm_sba.DRIVER:
        with hpm_sba.session(plan, watch.field_order(plan), backend, dll, receipt) as read:
            yield read
        return
    require('driver' not in plan and plan.get('transport', 'J-Link SWD') == 'J-Link SWD',
            'invalid SWD transport or options')
    spans = blocks(plan)
    count = len(plan["fields"])
    if backend is None:
        require("sram" in plan, "missing approved SRAM window")
        import pylink as backend

    def read(_elapsed):
        check_running(link)
        values = [None] * count
        for address, fields in spans:
            words = link.memory_read32(address, len(fields))
            require(isinstance(words, (list, tuple)) and len(words) == len(fields), "incomplete J-Link read")
            check_running(link)  # Stop before touching another span if the target was lost.
            for word, (index, fmt) in zip(words, fields, strict=True):
                require(type(word) is int and 0 <= word < 2**32, "invalid J-Link 32-bit word")
                (value,) = struct.unpack("<" + fmt, word.to_bytes(4, "little"))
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
