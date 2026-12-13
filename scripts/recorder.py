"""Generate an opt-in C11 recording hook and verify its linked object offline."""
import argparse
import hashlib
import re
import shutil
from pathlib import Path

if __package__:
    from . import acquisition as ac, trace_io as io, waveform_capture as wc
else:
    import acquisition as ac, trace_io as io, waveform_capture as wc


def design(spec):
    inputs = spec['inputs']
    io.names_ok(list(inputs))
    expressions = []
    for v in inputs.values():
        path = v['source']
        io.require(re.fullmatch(r'[A-Za-z_]\w*(?:(?:\.|->)[A-Za-z_]\w*|\[\d+\])*', path, re.ASCII),
                   'use a C field or constant array index')
        scale = wc.finite(v.get('scale', 1))
        io.require(1e-37 <= abs(scale) < 3.4e38, 'invalid float scale')
        expressions.append(f'(float)({path}) * {float(scale):.9e}f')
    control = ac.integer(spec['control_hz'])
    divisor = ac.integer(spec.get('divide', 1), 1, control)
    fs = control / divisor
    tick = ac.integer(spec['tick_hz'])
    io.require(1 <= tick / fs < 2**31, 'ambiguous counter delta')
    evidence = spec['sync_evidence']
    demand = dict(channels=len(inputs), min_hz=fs, synchronous=True,
                  pre_s=spec['pre_s'], post_s=spec['post_s'], band_hz=spec.get('band_hz', fs/10),
                  sources=[dict(kind='ram', hz=fs, bytes=spec['ram_bytes'], sync_evidence=evidence)])
    candidate = ac.budget(demand)['candidates'][0]
    io.require(not candidate['reasons'], str(candidate['reasons']))
    pre = candidate['capacity']-1-candidate['post_frames']
    schema = int(hashlib.sha256(io.encode(list(inputs.items())).encode()).hexdigest()[:8], 16) or 1
    ring = dict(format='ring', channels={k: v['unit'] for k, v in inputs.items()}, stride=divisor,
                capacity=candidate['capacity'], epoch=ac.integer(spec['epoch']), schema=schema,
                pre_frames=pre, post_frames=candidate['post_frames'], tick_hz=tick,
                max_gap_s=io.positive(spec['max_gap_s']), sync_evidence=evidence)
    ac.layout(ring)
    if 'environment' in spec or 'session_id' in spec:
        io.require(spec['environment'] in ('host','simulation','board') and spec['session_id'].strip(),
                   'name both the environment and acquisition session')
        ring.update(environment=spec['environment'],session_id=spec['session_id'])
    io.require(ring['max_gap_s'] >= 1/fs, 'gap limit below nominal period')
    trigger = spec['trigger']
    mode = trigger['mode']
    detect, save = 'event != 0', ''
    if mode != 'software':
        x = f'x[{list(inputs).index(trigger["signal"])}]'
        if mode == 'change':
            detect = f'ep_prev != {x}'
        else:
            level = wc.finite(trigger['level'])
            io.require(abs(level) < 3.4e38, 'trigger level out of range')
            a, b = {'rising': ('<', '>='), 'falling': ('>', '<=')}[mode]
            detect = f'ep_prev {a} {level:.9e}f && {x} {b} {level:.9e}f'
        detect = 'ep_trace.count && ' + detect
        save = f'ep_prev = {x};'
    ready = f'ep_trace.count >= {pre}u' if pre else '1'
    return ring, candidate, f'''/* Include in ONE producer translation unit after application declarations. */
#ifndef EP_HOOK_H
#define EP_HOOK_H
#if defined(EP_ENABLE) && EP_ENABLE
#define EP_CHANNELS {len(inputs)}
#define EP_CAPACITY {ring['capacity']}
#include "ep_ring.h"
volatile ep_ring ep_trace;
volatile uint32_t ep_early, ep_worst, ep_calls;
static uint32_t ep_skip, ep_pending;
static float ep_prev;
static inline int ep_begin(void) {{
    ep_skip = ep_pending = 0;
    ep_calls = 0; ep_worst = 0; ep_early = 0; ep_prev = 0;
    return ep_arm(&ep_trace, {ring['epoch']}u, {schema}u, {tick}u, {ring['post_frames']}u);
}}
static inline void ep_record(uint32_t seq, uint32_t tick, int event) {{
    if (ep_trace.state != 1 && ep_trace.state != 2) return;
#ifdef EP_CLOCK
    uint32_t start = EP_CLOCK();
#endif
    ep_pending |= (uint32_t)(event != 0);
    if (ep_skip) --ep_skip;
    else {{
        ep_skip = {divisor-1}u;
        const float x[] = {{{', '.join(expressions)}}};
        event = (int)ep_pending;
        ep_pending = 0;
        int fire = {detect};
        {save}
        if (fire && !({ready})) {{ ++ep_early; fire = 0; }}
        ep_push(&ep_trace, seq, tick, x, fire);
    }}
#ifdef EP_CLOCK
    uint32_t elapsed = (uint32_t)EP_CLOCK() - start;
    if (elapsed > ep_worst) ep_worst = elapsed;
    ++ep_calls;
#endif
}}
#else
#define ep_begin() (0)
#define ep_record(seq, tick, event) ((void)0)
#endif
#endif
'''


def generate(spec, out):
    ring, candidate, code = design(spec)
    out.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(Path(__file__).resolve().parents[1]/'assets/ep_ring.h', out/'ep_ring.h')
    (out/'ep_hook.h').write_text(code, encoding='ascii')
    io.save(out/'ring.json', ring)
    io.save(out/'design.json', dict(config=spec, estimate=candidate,
                                    hashes={k: wc.raw_digest(out/k) for k in ('ep_hook.h','ep_ring.h','ring.json')}))
    return candidate


def verify(root, elf, region, timing=None):
    from elftools.elf.elffile import ELFFile
    design_info = io.load(root/'design.json')
    spec = design_info['config']
    ring, estimate, code = design(spec)
    io.require(all(wc.raw_digest(root/k) == design_info['hashes'][k] for k in ('ep_hook.h','ep_ring.h','ring.json'))
               and (root/'ep_hook.h').read_text('ascii') == code and io.load(root/'ring.json') == ring,
               'modified generated input')
    lo, hi = [int(v, 0) for v in region]
    digest = wc.raw_digest(elf)
    with elf.open('rb') as stream:
        image = ELFFile(stream)
        io.require(image.little_endian and image.elfclass == 32 and image['e_type']=='ET_EXEC' and
                   image['e_machine'] in ('EM_ARM','EM_RISCV'), 'expected ARM/RV32 executable')
        symbols = image.get_section_by_name('.symtab')
        items = symbols.get_symbol_by_name('ep_trace') if symbols else None
        io.require(items and len(items)==1, 'expected one ep_trace')
        obj = items[0]
        start, size = obj['st_value'], obj['st_size']
        section = image.get_section(obj['st_shndx'])
        io.require(obj['st_info']['type']=='STT_OBJECT' and section['sh_flags'] & 3 == 3 and
                   section['sh_addr'] <= start < start+size <= section['sh_addr']+section['sh_size'] and
                   start%4==0 and lo <= start < start+size <= hi and size==estimate['ram_bytes'],
                   'incorrect ring ABI, allocation or RAM region')
    io.require(wc.raw_digest(elf)==digest, 'ELF changed')
    result = dict(elf_sha256=digest, symbol='ep_trace', address=hex(start), ring_bytes=size,
                  timing='unverified', schema=ring['schema'])
    if timing is not None:
        io.require(timing['elf_sha256']==digest and timing['epoch']==ring['epoch'], 'different timing run')
        ac.integer(timing['calls'], 1+(ring['capacity']-1)*ring['stride'])
        fraction = ac.integer(timing['worst_ticks'])*spec['control_hz']/io.positive(timing['clock_hz'])
        limit = io.positive(timing['max_fraction'])
        io.require(limit <= 1, 'invalid control-period budget')
        result.update(worst_fraction=fraction, timing='within_budget' if fraction<=limit else 'over_budget')
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest='cmd', required=True)
    make, check = sub.add_parser('generate'), sub.add_parser('verify')
    make.add_argument('spec', type=Path)
    check.add_argument('root', type=Path)
    check.add_argument('elf', type=Path)
    check.add_argument('--ram', nargs=2, required=True)
    check.add_argument('--timing', type=Path)
    for command in (make, check):
        command.add_argument('--out', type=Path, required=True)
    args = cli.parse_args()
    try:
        if args.cmd == 'generate':
            result = generate(io.load(args.spec), args.out)
        else:
            result = verify(args.root, args.elf, args.ram, io.load(args.timing) if args.timing else None)
            with args.out.open('x', encoding='utf8') as f:
                f.write(io.encode(result, 2))
        print(io.encode(result))
        if result.get('timing') == 'over_budget':
            raise SystemExit(1)
    except (KeyError, TypeError, ImportError, ValueError, OSError, ArithmeticError) as exc:
        cli.error(str(exc))
