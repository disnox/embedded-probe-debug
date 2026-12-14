"""Plan and record a finite, read-only J-Link SRAM trace to disk."""

import argparse
import csv
import math
import os
import secrets
import time
from contextlib import ExitStack, nullcontext
from pathlib import Path

if __package__:
    from . import jlink_reader as probe, trace_io as io
    from .waveform_capture import raw_digest
else:
    import jlink_reader as probe
    import trace_io as io
    from waveform_capture import raw_digest


def simulate(t):
    phase=t%2.5
    sign=1 if phase<1.25 else -1
    dt=phase%1.25
    ref=1200+400*sign
    fb=ref-sign*800*math.exp(-dt*8)*math.cos(dt*16)+6*math.sin(t*53)
    iq=1.2+sign*2.7*math.exp(-dt*6)+.12*math.sin(t*57)
    return [ref,fb,iq]


def config(plan=None,hz=100):
    names=plan.get('field_order',list(plan['fields'])) if plan else ['speed_ref','speed_fb','iq']
    units=[plan['units'].get(k,'') for k in names] if plan else ['rpm','rpm','A']
    return {'title':'变量观测','source':'J-Link · SRAM' if plan else '模拟信号',
            'names':names,'units':units,'requested_hz':hz,'mode':'live','max_gap_s':2.5/hz}


def stamp(path):
    stat=path.stat()
    return stat.st_ino,stat.st_size,stat.st_mtime_ns


def status_file(root,status):
    temp=root/'status.tmp'
    io.save(temp,status)
    temp.replace(root/'status.json')


def acquire(root,config,source,seconds,elf=None,plan=None,*,clock=time,receipt=None):
    cfg=dict(config,session_id=secrets.token_hex(16),requested_s=seconds)
    count=gaps=0
    first=max_gap=None
    status={'state':'waiting','clock':'host-monotonic','config':cfg,'requested_s':seconds,
            'session_id':cfg['session_id'],'environment':'board' if plan else 'simulation',
            'max_read_s':0,'version':1}
    period=1/cfg['requested_hz']
    partial=root/'samples.csv.part'
    timings=root/'midpoints.csv.part'
    hpm=plan is not None and plan.get('driver')==probe.hpm_sba.DRIVER
    if receipt is not None:
        status['probe']=receipt
    io.require(not any((root/name).exists() for name in ('status.json','samples.csv','samples.csv.part',
                   'profile.json','plan.json','status.tmp','midpoints.csv','midpoints.csv.part')), 'use a new session directory')
    try:
        status_file(root,status)
        if plan:
            io.save(root/'plan.json',plan)
            identity=stamp(elf)
            io.require(raw_digest(elf)==plan['elf_sha256'],'ELF changed before attaching')
        with ExitStack() as stack:
            stream=stack.enter_context(partial.open('x',encoding='utf-8',newline=''))
            if hpm:
                timing=stack.enter_context(timings.open('x',encoding='utf-8',newline=''))
                stamps=csv.writer(timing)
                stamps.writerow(cfg['names'])
                status['sample_basis']='sequential host reads; row end and per-word midpoint in seconds'
            read=stack.enter_context(source)
            writer=csv.writer(stream)
            writer.writerow(['time_s',*cfg['names']])
            status.update(start_unix_ns=time.time_ns(),state='running')
            status_file(root,status)
            start=next_tick=clock.monotonic()
            previous=None
            tick=0
            deadline=start+seconds
            while next_tick<deadline:
                wait=next_tick-clock.monotonic()
                if wait>0:
                    clock.sleep(wait)
                if plan:
                    io.require(stamp(elf)==identity,'ELF changed while sampling')
                before=clock.monotonic()
                if before>=deadline:
                    break
                values=read(before-start)
                end=clock.monotonic()
                if plan:
                    io.require(stamp(elf)==identity,'ELF changed during read')
                io.require(len(values)==len(cfg['names']), 'sample width mismatch')
                io.require(all(type(v) in (int,float) and math.isfinite(v) for v in values),
                           'non-finite or invalid sample')
                elapsed=end-start
                io.require(math.isfinite(end) and end>=before and (previous is None or elapsed>previous),
                           'non-monotonic host timestamp')
                status['max_read_s']=max(status['max_read_s'],end-before)
                if hpm:
                    mids=read.midpoints
                    io.require(len(mids)==len(values) and before<=mids[0]<=mids[-1]<=end and
                               all(a<b for a,b in zip(mids,mids[1:])), 'invalid HPM sample times')
                    stamps.writerow([t-start for t in mids])
                    timing.flush()
                writer.writerow([elapsed,*values])
                stream.flush()
                if previous is None:
                    first=elapsed
                else:
                    delta=elapsed-previous
                    max_gap=max(max_gap or 0,delta)
                    limit=cfg['max_gap_s']
                    gaps+=int(delta>limit and not math.isclose(delta,limit,rel_tol=1e-9))
                previous=elapsed
                count+=1
                # Use an absolute time grid. Missed ticks stay missing; never issue a burst to catch up.
                tick=max(tick+1,math.floor((clock.monotonic()-start)/period)+1)
                next_tick=start+tick*period
            os.fsync(stream.fileno())
            if hpm:
                os.fsync(timing.fileno())
        io.require(count>0,'no samples')
        if plan:
            io.require(raw_digest(elf)==plan['elf_sha256'],'ELF changed during session')
        profile={'input':{'format':'csv'},'clock':status['clock'],'loss':'unknown',
                 'session_id':cfg['session_id'],'environment':status['environment'],
                 'title':cfg['title'],'source':cfg['source'],'max_gap_s':cfg['max_gap_s'],
                 'signals':{k:{'unit':v} for k,v in zip(cfg['names'],cfg['units'],strict=True)}}
        io.save(root/'profile.json',profile)
        status.update(raw_sha256=raw_digest(partial),profile_sha256=raw_digest(root/'profile.json'))
        if hpm:
            status.update(midpoints_sha256=raw_digest(timings),plan_sha256=raw_digest(root/'plan.json'))
            timings.rename(root/'midpoints.csv')
        partial.rename(root/'samples.csv')
        status.update(state='sealed',total=count,elapsed_s=previous,first_s=first,stop_reason='time_limit',
                      gaps=gaps,max_gap_s=max_gap,rate_hz=(count-1)/(previous-first) if count>1 else None)
        status_file(root,status)
    except BaseException as exc:
        status.update(state='interrupted',total=count,reason=type(exc).__name__,detail=str(exc))
        try:
            status_file(root,status)
        except OSError:
            # A full disk can block even the error receipt. Never mask the original failure.
            pass
        raise
    return status


def build_parser():
    cli=argparse.ArgumentParser(description=__doc__)
    sub=cli.add_subparsers(dest='cmd',required=True)
    plot=sub.add_parser('plot',allow_abbrev=False,help='render a sealed session with Style B (offline)')
    plot.add_argument('session',type=Path)
    plot.add_argument('--view',type=Path,help='optional Style B panel configuration')
    plot.add_argument('--font',type=Path)
    plot.add_argument('--out',type=Path,required=True,help='new directory for the bundle')
    for cmd in ('plan','simulate','jlink'):
        p=sub.add_parser(cmd,allow_abbrev=False)
        if cmd in ('plan','jlink'):
            p.add_argument('elf',type=Path)
            p.add_argument('profile',type=Path)
        if cmd=='jlink':
            p.add_argument('--dll',type=Path,help='absolute path to a trusted SEGGER JLink_x64.dll (SWD or HPM JTAG)')
            p.add_argument('--verify-flash',action='store_true',help='verify live Flash anchor bytes match ELF before reading RAM')
            p.add_argument('--plan',type=Path,required=True,help='reviewed plan from the same firmware')
            p.add_argument('--attach',action='store_true',required=True,help='connect the specified physical probe')
        if cmd in ('simulate','jlink'):
            p.add_argument('--hz',type=int,default=100)
            p.add_argument('--seconds',type=float,required=True)
        p.add_argument('--out',type=Path,required=True,help='new file for plan, new directory for captures')
    return cli


def main():
    cli=build_parser()
    args=cli.parse_args()
    try:
        if args.cmd=='plot':
            if __package__:
                from .plot_session import plot
            else:
                from plot_session import plot
            plot(args.session,args.out,args.view,args.font)
            print(args.out/'overview.png')
            return 0
        plan=None
        if args.cmd in ('plan','jlink'):
            plan=probe.plan_for(args.elf,io.load(args.profile))
        if args.cmd=='plan':
            with args.out.open('x',encoding='utf-8') as f:
                f.write(io.encode(plan,2)+'\n')
            print(args.out)
            return 0
        io.require(1<=args.hz<=1000 and .1<=args.seconds<=3600 and args.seconds*args.hz<=1_000_000,
                   'require 1–1000 Hz, 0.1–3600 s, up to 1 million requested samples')
        if plan:
            io.require(plan==io.load(args.plan),'plan or ELF changed; review again')
            if args.dll:
                io.require(args.dll.is_absolute() and args.dll.is_file(), 'use an absolute SEGGER DLL path')
        args.out.mkdir(parents=True,exist_ok=False)
        receipt={} if plan and (plan.get('driver')==probe.hpm_sba.DRIVER or getattr(args,'verify_flash',False)) else None
        verify_elf=args.elf if getattr(args,'verify_flash',False) else None
        source=probe.reader(plan,dll=args.dll,receipt=receipt,verify_elf=verify_elf) if plan else nullcontext(simulate)
        status=acquire(args.out,config(plan,args.hz),source,args.seconds,getattr(args,'elf',None),plan,receipt=receipt)
        print(io.encode(status))
        return 0
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        cli.error(f'{type(exc).__name__}: {exc}')


if __name__=='__main__':
    raise SystemExit(main())
