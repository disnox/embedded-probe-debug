"""Budget an observation and decode frozen EPC2 snapshots or structured telemetry."""
import argparse
import csv
import math
import struct
from pathlib import Path
from statistics import median

if __package__:
    from . import trace_io as io, waveform_capture as wc
else:
    import trace_io as io, waveform_capture as wc

HEADER = struct.Struct('<12I')
MASK = 0xffffffff


def integer(v, lo=1, hi=MASK):
    io.require(type(v) is int and lo <= v <= hi, f'expected integer in [{lo}, {hi}]')
    return v


def budget(cfg):
    n = integer(cfg['channels'], 1, 12)
    pre, post = cfg.get('pre_s', 0), io.positive(cfg['post_s'])
    if pre != 0:
        io.positive(pre)
    simultaneous = cfg.get('synchronous', False)
    io.require(type(simultaneous) is bool, 'invalid synchronous request')
    hz = max(io.positive(cfg['min_hz']) if 'min_hz' in cfg else 0,
             10*io.positive(cfg['band_hz']) if 'band_hz' in cfg else 0,
             10/io.positive(cfg['rise_s']) if 'rise_s' in cfg else 0)
    io.require(hz > 0, 'specify bandwidth, rate or shortest transition')
    estimates = []
    for src in cfg['sources']:
        kind = src['kind']
        io.require(kind in ('poll', 'ram','rtt','serial','emberprobe','scope','logic'), 'unknown source')
        fs = io.positive(src['hz'])
        count = math.ceil(pre*fs)+math.ceil(post*fs)+1
        size = HEADER.size + count*(8+4*n)
        rate = fs*integer(src.get('frame_bytes',8+4*n), 8+4*n)
        reasons = []
        if fs < hz:
            reasons.append('insufficient rate')
        if simultaneous and (kind=='poll' or not isinstance(src.get('sync_evidence'),str) or not src['sync_evidence'].strip()):
            reasons.append('need a shared snapshot or simultaneous sampling evidence')
        if kind=='ram' and (size > integer(src['bytes']) or count>100000):
            reasons.append('RAM or frame budget exceeded')
        if pre and kind!='ram' and src.get('history_s',0) < pre:
            reasons.append('pre-trigger history too short')
        if kind in ('serial','rtt') and rate > io.positive(src['payload_Bps']):
            reasons.append('payload throughput exceeded')
        if src.get('worst_gap_s') is not None and io.positive(src['worst_gap_s']) > 1/hz:
            reasons.append('measured gap exceeds time resolution')
        estimates.append(dict(kind=kind, hz=fs, post_frames=math.ceil(post*fs), capacity=count,
                              ram_bytes=size, payload_Bps=rate, reasons=reasons))
    return dict(required_hz=hz, candidates=estimates,
                selected=next((i for i,e in enumerate(estimates) if not e['reasons']),None),
                basis='first feasible source in declared preference order; verify actual intervals and anti-aliasing')


def layout(cfg):
    names = list(cfg['channels'])
    io.names_ok(names)
    io.require(all(isinstance(u,str) and u.strip() for u in cfg['channels'].values()), 'missing units')
    io.require(not set(names) & {'sequence','tick','time_ms','time_us'}, 'reserved column name')
    integer(cfg['tick_hz'])
    return names, struct.Struct('<II'+'f'*len(names))


def header(data, cfg):
    names, record = layout(cfg)
    io.require(len(data)>=HEADER.size,'truncated ring header')
    cap = integer(cfg['capacity'],2,100000)
    h = HEADER.unpack_from(data)
    io.require(h[:6] == (0x32435045,integer(cfg['epoch']),integer(cfg['schema']),len(names),cap,cfg['tick_hz']),
               'ring identity, channel count or clock mismatch')
    head,count,trig,post,left,state = h[6:]
    io.require(state==3 and not left, 'capture still active or unarmed')
    io.require(0 <= head < cap and post < count <= cap and count >= 2 and trig < cap and
               (count==cap or head==count) and (trig+post+1)%cap==head, 'invalid trigger or ring cursor')
    io.require(post==integer(cfg['post_frames'],0,cap-1), 'different trigger window')
    return record, [(head-count+i)%cap for i in range(count)], count-post-1


def decode(raw, cfg):
    _, frame = layout(cfg)
    if cfg.get('format','ring')=='ring':
        frame, slots, trigger = header(raw,cfg)
        io.require(len(raw)==HEADER.size+cfg['capacity']*frame.size, 'truncated or oversized dump')
        rows = [frame.unpack_from(raw,HEADER.size+i*frame.size) for i in slots]
    else:
        io.require(cfg['format']=='frames' and len(raw)%frame.size==0 and 2<=len(raw)//frame.size<=100000,
                   'invalid RTT/UART frame stream')
        rows = list(frame.iter_unpack(raw))
        trigger = integer(cfg.get('trigger_index',0),0,len(rows)-1)
    return rows, trigger


def telemetry(path, cfg):
    names,_ = layout(cfg)
    with path.open(encoding='utf-8-sig',newline='') as f:
        reader = csv.DictReader(f)
        keys = [cfg['sequence'], cfg['tick'], *names]
        io.require(len(set(keys))==len(keys) and reader.fieldnames and len(reader.fieldnames)==len(set(reader.fieldnames))
                   and set(keys)<=set(reader.fieldnames),'ambiguous telemetry columns')
        rows = []
        for row in reader:
            io.require(len(rows)<100000 and None not in row and None not in row.values(), 'bad CSV row or too many frames')
            rows.append((integer(int(row[keys[0]]),0),integer(int(row[keys[1]]),0),*(wc.finite(row[k]) for k in names)))
    return rows, integer(cfg['trigger_index'],0,len(rows)-1)


def export(rows, trigger, cfg, out, digest):
    names,_ = layout(cfg)
    io.require(len(rows)>=2 and all(math.isfinite(v) for r in rows for v in r), 'short or nonfinite trace')
    stride = integer(cfg.get('stride',1))
    io.require(trigger>=integer(cfg.get('pre_frames',0),0,99999),'insufficient pre-trigger history')
    if 'expected_frames' in cfg:
        io.require(len(rows)==integer(cfg['expected_frames'],2,100000),'unexpected frame count')
    if 'post_frames' in cfg:
        io.require(len(rows)-trigger-1==integer(cfg['post_frames'],0,99999),'unexpected post-trigger length')
    ticks, lost = [0], 0
    for a,b in zip(rows, rows[1:]):
        ds, dt = (b[0]-a[0])&MASK, (b[1]-a[1])&MASK
        io.require(0<ds<=MASK//2 and ds%stride==0 and 0<dt<=MASK//2, 'duplicate, reordered or reset counter')
        lost += ds//stride-1
        ticks.append(ticks[-1]+dt)
    times = [(v-ticks[trigger])/cfg['tick_hz'] for v in ticks]
    periods = [b-a for a,b in zip(times,times[1:])]
    limit = io.positive(cfg['max_gap_s'])
    gaps = sum(dt>limit*(1+1e-9) for dt in periods)
    evidence = cfg.get('sync_evidence','')
    io.require(isinstance(evidence,str),'sync_evidence must be text')
    with (out/'samples.csv').open('x',newline='',encoding='utf8') as f:
        w = csv.writer(f)
        w.writerow(['time_s',*names])
        w.writerows([t,*r[2:]] for t,r in zip(times,rows))
    with (out/'counters.csv').open('x',newline='',encoding='utf8') as f:
        w = csv.writer(f)
        w.writerow(['sequence','tick'])
        w.writerows(r[:2] for r in rows)
    status = dict(format='device-frames-v1', raw_sha256=digest, clock='device-tick',
                  samples_sha256=wc.raw_digest(out/'samples.csv'),counters_sha256=wc.raw_digest(out/'counters.csv'),
                  trigger_index=trigger, time_s=[times[0],times[-1]],frames=len(rows), missing=lost, gaps=gaps,
                  loss='detected' if lost or gaps else 'none', max_gap_s=max(periods), median_hz=1/median(periods),
                  config=cfg, sync_evidence=evidence.strip())
    profile = dict(clock=status['clock'],input={'format':'csv'}, max_gap_s=limit,loss=status['loss'],sync_evidence=status['sync_evidence'],
                   loss_evidence='counters.csv',signals={n:{'unit':u} for n,u in cfg['channels'].items()})
    io.save(out/'profile.json',profile)
    io.save(out/'frames.json',status)
    return status


def ingest(path,cfg,out):
    digest = wc.raw_digest(path)
    if cfg.get('format')=='csv':
        rows,trigger = telemetry(path,cfg)
    else:
        io.require(path.stat().st_size <= 5600048, 'frame source too large')
        rows,trigger = decode(path.read_bytes(),cfg)
    io.require(wc.raw_digest(path)==digest,'source changed')
    return export(rows,trigger,cfg,out,digest)


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    sub = cli.add_subparsers(dest='cmd',required=True)
    for name in ('budget','decode'):
        p = sub.add_parser(name)
        if name=='decode':
            p.add_argument('source',type=Path)
        p.add_argument('config',type=Path)
        p.add_argument('--out',required=True,type=Path)
    args = cli.parse_args()
    try:
        config = io.load(args.config)
        args.out.mkdir(parents=True,exist_ok=False)
        if args.cmd=='budget':
            result=budget(config)
            io.save(args.out/'budget.json',result)
        else:
            result=ingest(args.source,config,args.out)
        print(io.encode(result))
    except (ValueError,OSError,TypeError,KeyError,struct.error) as exc:
        cli.error(str(exc))
