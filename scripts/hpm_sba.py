"""HPM RV32 JTAG DTM 0.13. Only issue 32-bit system bus reads, never attach a CPU."""

import math
import struct
import time
from contextlib import contextmanager
from hashlib import sha256

if __package__:
    from .trace_io import require
else:
    from trace_io import require


DRIVER = 'hpm-jtag-sba'
TRANSPORT = 'J-Link JTAG · RV32 SBA'
# Device limits are hardware properties. A project can narrow the DLM window.
ILM_END = 0x40000
DLM_START, DLM_END = 0x200000, 0x240000
IDCODE, DTMCS = 0x1000563D, 0x7071
DMCONTROL, DMSTATUS = 0x10, 0x11
SBCS, SBADDRESS0, SBDATA0 = 0x38, 0x39, 0x3C
IDLE = 0x20040407
READ_ON_ADDRESS = 0x100000
BUSY, ERRORS = 0x200000, 0x407000
FORMATS = {'u32': '<I', 'i32': '<i', 'f32': '<f'}


def data_window(settings):
    require(settings['target'].upper() in ('HPM6E8Y', 'HPM6E8YXGNX'), 'unsupported HPM target')
    require(settings['speed_khz'] <= 4000, 'HPM JTAG speed exceeds 4000 kHz')
    expected = settings.get('initial_dmcontrol')
    require(type(expected) is int and expected in (0, 1), 'review initial_dmcontrol (0 or 1)')
    bounds = settings.get('sram')
    require(isinstance(bounds, list) and len(bounds) == 2 and all(isinstance(x, str) for x in bounds),
            'expected HPM DLM address pair')
    lo, hi = (int(x, 0) for x in bounds)
    require(DLM_START <= lo < hi <= DLM_END, 'outside HPM DLM')
    return lo, hi


def fingerprint(image):
    """Distribute code probes across the immutable executable segment containing the entry."""
    entry = image['e_entry']
    segments = [s for s in image.iter_segments(type='PT_LOAD')
                if s['p_flags'] & 1 and s['p_vaddr'] <= entry < s['p_vaddr'] + s['p_filesz']]
    require(len(segments) == 1, 'expected one executable load segment containing entry')
    code = segments[0]
    start, size = code['p_vaddr'], code['p_filesz']
    require(start == code['p_paddr'] and start % 4 == 0 and start + size <= ILM_END
            and size >= 128 and not code['p_flags'] & 2, 'requires immutable RAM code in HPM ILM')
    data = code.data()
    require(len(data) == size, 'truncated ILM segment')
    offsets = [4 * (i * (size // 4 - 1) // 31) for i in range(32)]
    sample = b''.join(data[i:i+4] for i in offsets)
    require(len(set(struct.unpack('<32I', sample))) >= 4, 'insufficient distinct ILM words')
    return {'idcode': hex(IDCODE), 'dtmcs': hex(DTMCS), 'ilm_words': [hex(start+i) for i in offsets],
            'sample_sha256': sha256(sample).hexdigest()}


def words(plan, names):
    lo, hi = data_window(plan)
    result = []
    for name in names:
        field = plan['fields'][name]
        address, kind = int(field['address'], 0), field['kind']
        require(lo <= address <= hi-4 and address % 4 == 0 and field['width_bytes'] == 4
                and kind in FORMATS, f'{name}: expected a typed aligned DLM word')
        result.append((address, FORMATS[kind]))
    require(len(set(a for a, _ in result)) == len(result), 'duplicate HPM DLM word')
    return result


def scan(link, instruction, width, value=0):
    # One 5-bit IR. Start/end in Run-Test/Idle, with >=7 idle clocks after a scan.
    link.jtag_send(3, 0, 4)
    link.jtag_send(16, instruction, 5)
    link.jtag_send(3, 0, 4)
    if width == 41:
        link.jtag_send(0, value & 0xffffffff, 32)
        link.jtag_send(1 << 8, value >> 32, 9)
    else:
        link.jtag_send(1 << 31, value, 32)
    link.jtag_send(1, 0, 10)
    raw = bytes(link.jtag_read(13, width))
    require(len(raw) >= (width+7)//8, 'short JTAG scan')
    return int.from_bytes(raw, 'little') & ((1 << width)-1)


class Bus:
    def __init__(self, link, allowed):
        self.link = link
        self.allowed = allowed

    def dmi(self, reg, value=None):
        # SBDATA0 is read-only. SBADDRESS0 is also used to restore the selector with triggers off.
        if value is None:
            require(reg in (DMCONTROL, DMSTATUS, SBCS, SBADDRESS0, SBDATA0), 'invalid DMI read')
            op = 1
        else:
            require((reg == DMCONTROL and value in (0, 1)) or reg == SBADDRESS0 or
                    (reg == SBCS and (value & ~ERRORS) in (0x40000, 0x140000)), 'invalid DMI write')
            op = value << 2 | 2
        require(scan(self.link, 17, 41, reg << 34 | op) & 3 == 0, 'DMI transaction not ready')
        reply = scan(self.link, 17, 41)
        require(reply & 3 == 0, 'DMI transaction failed')
        return (reply >> 2) & 0xffffffff

    def running(self):
        status = self.dmi(DMSTATUS)
        require(status & 0xffff == 0x0ca2, f'HPM not running or unavailable: {status:#x}')
        return hex(status)

    def ready(self):
        for _ in range(8):
            status = self.dmi(SBCS)
            if not status & BUSY:
                return status
        raise ValueError('SBA busy timeout')

    def read(self, address):
        require(address in self.allowed, 'word outside reviewed HPM plan')
        self.dmi(SBADDRESS0, address)
        require(self.ready() == (IDLE | READ_ON_ADDRESS), 'SBA fault or configuration changed')
        return self.dmi(SBDATA0).to_bytes(4, 'little')

    @contextmanager
    def active(self, expected, audit):
        dm = self.dmi(DMCONTROL)
        audit['dm_before'] = dm
        require(dm == expected, 'unexpected DMCONTROL, check ownership')
        try:
            if not dm:
                self.dmi(DMCONTROL, 1)
            require(self.dmi(DMCONTROL) == 1, 'debug module unavailable')
            audit['status_before'] = self.running()
            sb = self.dmi(SBCS)
            audit['sbcs_before'] = hex(sb)
            require(sb == IDLE, 'SBA not in verified idle configuration')
            address = self.dmi(SBADDRESS0)
            try:
                self.dmi(SBCS, 0x140000)
                require(self.ready() == (IDLE | READ_ON_ADDRESS), 'SBA setup failed')
                yield
            finally:
                # Restore even on exceptions. Clear only error bits raised in this session.
                self.dmi(SBCS, 0x40000 | (self.ready() & ERRORS))
                require(self.dmi(SBCS) == sb, 'SBA triggers still active, selector not restored')
                self.dmi(SBADDRESS0, address)
                audit['selector_restored'] = self.dmi(SBADDRESS0) == address
                audit['sbcs_after'] = hex(self.dmi(SBCS))
                require(audit['selector_restored'] and audit['sbcs_after'] == hex(sb), 'SBA restore failed')
                audit['status_after'] = self.running()
        finally:
            if not dm:
                self.dmi(DMCONTROL, 0)
            audit['dm_after'] = self.dmi(DMCONTROL)
            require(audit['dm_after'] == dm, 'DMCONTROL restore failed')


@contextmanager
def session(plan, names, backend, dll, receipt):
    require(plan['transport'] == TRANSPORT, 'HPM requires JTAG SBA')
    fields = words(plan, names)
    ident = plan['identity']
    code = [int(x, 0) for x in ident['ilm_words']]
    require(len(code) == len(set(code)) == 32 and all(0 <= a < ILM_END and a % 4 == 0 for a in code)
            and ident['idcode'] == hex(IDCODE) and ident['dtmcs'] == hex(DTMCS), 'invalid ILM identity plan')
    audit = receipt if receipt is not None else {}
    if backend is None:
        import pylink as backend
    link = backend.JLink(lib=backend.library.Library(dllpath=str(dll))) if dll else backend.JLink()
    try:
        link.disable_dialog_boxes()
        link.open(serial_no=plan['probe_sn'])
        require(link.serial_number == plan['probe_sn'], 'probe serial mismatch')
        audit['vref_mV'] = link.hardware_status.VTarget
        require(3100 < audit['vref_mV'] < 3500, 'unexpected HPM VTref')
        require(link.set_tif(backend.enums.JLinkInterfaces.JTAG), 'JTAG selection failed')
        link.set_speed(plan['speed_khz'])
        link.jtag_send(31, 0, 6)
        link.jtag_flush()
        require(scan(link, 1, 32) == IDCODE and scan(link, 16, 32) == DTMCS, 'HPM JTAG identity mismatch')
        allowed = set(code) | {a for a, _ in fields}
        if 'snapshot' in plan:
            start, length = fields[0][0], plan['snapshot']['bytes']
            lo, hi = data_window(plan)
            require(lo <= start < start+length <= hi and length%4==0, 'invalid ring span')
            allowed.update(range(start,start+length,4))
        bus = Bus(link, allowed)

        def verify(stage):
            digest = sha256(b''.join(bus.read(a) for a in code)).hexdigest()
            audit[stage] = digest
            require(digest == ident['sample_sha256'], 'HPM ILM fingerprint mismatch')

        # Keep the timestamps outside the callback. A self-reference would defer PyLink
        # destruction until cyclic GC, when its native library may have been unloaded.
        midpoints = []

        def read(_elapsed):
            bus.running()
            midpoints.clear()
            values = []
            for address, fmt in fields:
                before = time.monotonic()
                raw = bus.read(address)
                midpoints.append((before + time.monotonic()) / 2)
                value, = struct.unpack(fmt, raw)
                require(math.isfinite(value), 'non-finite HPM sample')
                values.append(value)
            bus.running()
            return values

        read.midpoints = midpoints
        if 'snapshot' in plan:
            def block(offset, count):
                require(0<=offset<offset+count<=length and offset%4==count%4==0,'outside snapshot')
                bus.running()
                data = b''.join(bus.read(start+i) for i in range(offset,offset+count,4))
                bus.running()
                return data
            read.block = block
        with bus.active(plan['initial_dmcontrol'], audit):
            verify('ilm_before')
            yield read
            verify('ilm_after')
        require(scan(link, 1, 32) == IDCODE, 'TAP lost on exit')
    finally:
        link.close()
