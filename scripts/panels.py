"""Bind an explicit EmberProbe panel to a reviewed ELF. Mutations require separate flags."""
import argparse
import csv
import math
from pathlib import Path
import subprocess
import time

if __package__:
    from . import ember, trace_io as io
else:
    import ember, trace_io as io


NODE = '''const [client,root,op,args]=process.argv.slice(1);
require(client).call(root,op,JSON.parse(args)).then(data=>console.log(JSON.stringify(data)))
.catch(e=>{console.error(e.code||e.message);process.exitCode=1;});'''


def bridge(tools, workspace, out, receipt):
    client = tools.parent/'_emberprobe/agent-client.js'
    receipt['client_sha256'] = ember.raw_digest(client)

    def call(op, **params):
        label = str(len(receipt['calls']))+'-'+op
        receipt['calls'].append(dict(method=op, params=params))
        log = out/(label+'.json')
        with log.open('xb') as f, (out/(label+'.log')).open('xb') as err:
            p = subprocess.run(['node','-e',NODE,str(client),str(workspace),op,io.encode(params)],
                               stdin=subprocess.DEVNULL, stdout=f, stderr=err, timeout=60)
        io.require(p.returncode==0, f'{op} failed, inspect {label}.log')
        reply = io.load(log)
        io.require(isinstance(reply,dict) and 'error' not in reply and reply.get('ok') is not False
                   and reply.get('firmwareConsistency')!='mismatch', f'check {op} reply')
        return reply
    return call


def inspect_panel(call, spec, root):
    panel = spec['panel']
    io.require(type(panel) is int and 1<=panel<=1000, 'invalid panel')
    items = call('chart.panels.list')['panels']
    matches = [p for p in items if p['panelId']==panel]
    io.require(len(matches)==1 and matches[0]['ready'] is True, 'panel unavailable')
    elf = call('variables.list',count=1)['elf']
    path = elf if isinstance(elf,str) else (elf.get('path') or elf.get('file'))
    image = (root/path).resolve(strict=True)
    io.require(image==(root/spec['elf']).resolve(strict=True) and ember.raw_digest(image)==spec['elf_sha256'],
               'Bridge ELF differs from review')
    chart = call('watch.list',panelId=panel)['chart']
    io.require(chart['panelId']==panel,'wrong watch panel')
    watched = {v['name']:v.get('type','') for v in chart['variables']}
    io.require(len(watched)==len(chart['variables']),'ambiguous watch')
    for name, meta in spec['signals'].items():
        io.require(math.isfinite(meta.get('scale',1)) and meta.get('scale',1)!=0 and
                   math.isfinite(meta.get('offset',0)), 'invalid scaling')
        io.require(meta['unit'].strip() and (name not in watched or not meta.get('type') or
                   watched[name]==meta['type']), 'unknown unit or watch type mismatch')
    status = ember._status(call('sampling.status'))
    history = call('chart.history.status',panelId=panel)
    io.require(history['panelId']==panel, 'wrong history panel')
    return dict(status=status, watches=watched, missing=sorted(set(spec['signals'])-set(watched)),
                history=history)


def synchronize(call, root, spec, receipt, add=False, start=False):
    io.names_ok(list(spec['signals']))
    delay = spec.get('interval_ms',200)
    io.require(type(delay) is int and 20<=delay<=10000,'interval must be 20..10000 ms')
    initial = receipt['initial'] = inspect_panel(call,spec,root)
    latest = initial
    if add or start:
        io.require(spec.get('board_evidence','').strip(),'confirm board identity before changing shared state')
        io.require(initial['status'].get('starting') is False,'sampling transition')
    if add and initial['missing']:
        call('watch.add',destination='chart',panelId=spec['panel'],variables=initial['missing'],
             types={k:spec['signals'][k]['type'] for k in initial['missing'] if spec['signals'][k].get('type')})
        latest = inspect_panel(call,spec,root)
        io.require(not latest['missing'] and initial['watches'].items()<=latest['watches'].items(),
                   'watch update incomplete or previous entries changed')
    state = latest['status']
    if start:
        io.require(not latest['missing'] and state.get('starting') is False, 'watch list incomplete or pending')
        if state.get('running') is False and not state.get('intentEnabled'):
            call('sampling.start', intervalMs=delay)
            latest = inspect_panel(call,spec,root)
    receipt['current'] = latest
    return latest


def check_data(spec, export, earliest_ms):
    io.require(export['state']=='exported' and export['same_status_fields'], 'incomplete or unstable export')
    data = export['csv']
    signals = {}
    for name, meta in spec['signals'].items():
        hits = [k for k in data['valid'] if k==name or k.startswith(name+' [')]
        io.require(len(hits)==1 and data['valid'][hits[0]]>=2, 'missing or ambiguous chart data')
        signals[hits[0]] = {'unit':meta['unit']}
    path = Path(export['directory'])/'history.csv'
    io.require(ember.raw_digest(path)==data['raw_sha256'],'export changed')
    with path.open(encoding='utf-8-sig',newline='') as f:
        counts = dict.fromkeys(signals,0)
        for row in csv.DictReader(f):
            if ember._stamp(row['time'])>ember._stamp(earliest_ms):
                for k in counts:
                    counts[k] += int(bool(row[k].strip()))
    io.require(min(counts.values())>=2, 'no fresh samples on all requested channels')
    return dict(input={'format':'emberprobe','channels':list(signals)},clock='UTC asynchronous',loss='unknown',signals=signals,
                source='EmberProbe UTC chart export, asynchronous host observations')


def prepare_export(folder, spec, profile):
    """Keep the UTC export immutable, scale only a named derived CSV."""
    columns = profile['input']['channels']
    source = folder/'export/history.csv'
    target = folder/'scaled.csv'
    with source.open(encoding='utf-8-sig',newline='') as src, target.open('x',encoding='utf8',newline='') as dst:
        writer = csv.writer(dst)
        writer.writerow(['time',*columns])
        for row in csv.DictReader(src):
            values = []
            for name, meta in zip(columns,spec['signals'].values(),strict=True):
                raw = row[name].strip()
                value = float(raw)*meta.get('scale',1)+meta.get('offset',0) if raw else None
                io.require(value is None or math.isfinite(value),'scaled value overflow')
                values.append(value)
            writer.writerow([row['time'],*values])
    return dict(file=target.name,sha256=ember.raw_digest(target),signals=spec['signals'])


def main():
    cli = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    cli.add_argument('spec',type=Path)
    for name in ['tools','workspace','out']:
        cli.add_argument('--'+name,type=Path,required=True)
    cli.add_argument('--add',action='store_true')
    cli.add_argument('--start',action='store_true')
    cli.add_argument('--collect',type=int,metavar='SECONDS')
    a = cli.parse_args()
    root = a.workspace.resolve(strict=True)
    out = (root/a.out).resolve()
    io.require(root in out.parents, 'choose a new output directory inside workspace')
    if a.collect is not None:
        io.require(1<=a.collect<=120,'choose 1 to 120 seconds')
    out.mkdir(parents=True,exist_ok=False)
    receipt = dict(state='failed',calls=[],sampling_data_confirmed=False)
    try:
        spec = io.load(a.spec)
        tools = a.tools.resolve(strict=True)
        call = bridge(tools,root,out,receipt)
        current = synchronize(call,root,spec,receipt,a.add,a.start)
        if a.collect:
            io.require(not current['missing'], 'missing watches')
            epoch = time.time_ns()//1000000
            time.sleep(a.collect)
            final = receipt['final'] = inspect_panel(call,spec,root)
            io.require(not final['missing'] and final['status'].get('running') is True and
                       final['status'].get('canRead') is True and final['status'].get('starting') is False,
                       'sampling not active')
            target = out/'export'
            export = ember.run('export',tools,root,target,panel=spec['panel'],last=a.collect)
            profile = check_data(spec,dict(export,directory=target),epoch)
            receipt['derived'] = prepare_export(out,spec,profile)
            io.save(out/'profile.json',profile)
            csv_info = export['csv']
            span = (ember._stamp(csv_info['last_utc'])-ember._stamp(csv_info['first_utc'])).total_seconds()
            receipt.update(sampling_data_confirmed=True,csv=csv_info, span_s=span,
                           effective_hz={k:(csv_info['valid'][k]-1)/span for k in profile['signals']})
        receipt['state'] = 'collected' if a.collect else 'inspected'
        print(receipt['state'])
    except Exception as exc:
        receipt['error'] = str(exc)
        cli.error(str(exc))
    finally:
        io.save(out/'receipt.json',receipt)


if __name__=='__main__':
    main()
