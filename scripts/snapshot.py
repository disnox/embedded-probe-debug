"""Review an ELF-owned ep_ring, then fetch the frozen object without arming it."""
import argparse
from pathlib import Path

if __package__:
    from . import acquisition as ac, jlink_reader as probe, trace_io as io, waveform_capture as wc
else:
    import acquisition as ac, jlink_reader as probe, trace_io as io, waveform_capture as wc


def plan_for(elf, config):
    from elftools.elf.elffile import ELFFile
    name, cfg = config['symbol'], config['ring']
    io.require(name.isidentifier() and cfg.get('format','ring')=='ring','expected a ring object')
    _, frame = ac.layout(cfg)
    size = ac.HEADER.size+frame.size*ac.integer(cfg['capacity'],2,100000)
    ac.integer(cfg['epoch'])
    ac.integer(cfg['schema'])
    ac.integer(cfg['post_frames'],0,cfg['capacity']-1)
    io.positive(cfg['max_gap_s'])
    io.require('symbols' not in config['probe'],'snapshot requires a dedicated probe profile')
    plan = probe.plan_for(elf,dict(config['probe'],symbols={name+'.magic':'u32'}))
    with elf.open('rb') as f:
        image = ELFFile(f)
        obj, = image.get_section_by_name('.symtab').get_symbol_by_name(name)
        io.require(obj['st_size']==size and obj['st_value']==int(plan['fields'][name+'.magic']['address'],0),
                   'ABI size or start differs from ELF object')
    io.require(wc.raw_digest(elf)==plan['elf_sha256'],'ELF changed')
    plan['snapshot'] = dict(symbol=name, bytes=size, config=cfg, order=list(cfg['channels']))
    return plan


def fetch(read, cfg, size):
    before = read.block(0,ac.HEADER.size)
    frame,slots,_ = ac.header(before,cfg)
    used=ac.HEADER.size+len(slots)*frame.size
    io.require(used<=size,'ring span mismatch')
    data = b''.join(read.block(i,min(512,used-i)) for i in range(0,used,512))+bytes(size-used)
    io.require(before==data[:ac.HEADER.size]==read.block(0,ac.HEADER.size),'snapshot changed, discard')
    return data


def capture(elf, config, reviewed, out, dll=None, backend=None):
    plan = plan_for(elf,config)
    io.require(plan==reviewed,'reviewed plan differs, including column order')
    io.require(not dll or (dll.is_absolute() and dll.is_file()),'need trusted absolute DLL path')
    out.mkdir(parents=True,exist_ok=False)
    audit = {}
    io.save(out/'plan.json',plan)
    try:
        with probe.reader(plan,backend,dll=dll,receipt=audit) as read:
            raw = fetch(read,config['ring'],plan['snapshot']['bytes'])
        (out/'frozen.bin').write_bytes(raw)
        result = ac.ingest(out/'frozen.bin',config['ring'],out)
    except BaseException as exc:
        io.save(out/'receipt.json',dict(state='interrupted',probe=audit,reason=str(exc)))
        raise
    io.save(out/'receipt.json',dict(state='sealed',probe=audit,frames_sha256=wc.raw_digest(out/'frames.json')))
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    cli.add_argument('elf',type=Path)
    cli.add_argument('config',type=Path)
    cli.add_argument('--out',type=Path,required=True)
    cli.add_argument('--plan',type=Path)
    cli.add_argument('--attach',action='store_true')
    cli.add_argument('--dll',type=Path)
    args=cli.parse_args()
    try:
        cfg=io.load(args.config)
        if args.attach and args.plan:
            print(io.encode(capture(args.elf,cfg,io.load(args.plan),args.out,args.dll)))
        else:
            io.require(not args.attach and not args.plan and not args.dll,'use --attach with --plan for hardware')
            plan=plan_for(args.elf,cfg)
            with args.out.open('x',encoding='utf8') as f:
                f.write(io.encode(plan,2)+'\n')
    except (OSError,ValueError,TypeError,ImportError,KeyError) as exc:
        cli.error(str(exc))
