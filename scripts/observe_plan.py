"""Rank associated variables from source and ELF. This command never touches hardware."""
import argparse
import re
from pathlib import Path

if __package__:
    from . import project_inspect as project, elf_symbols, jlink_reader, trace_io as io, flow
else:
    import project_inspect as project, elf_symbols, jlink_reader, trace_io as io, flow


QUANTITIES = ('速度 转速 speed spd rpm velocity vel', '电压 voltage volt vbus',
              '电流 current iq id ia ib ic curr', '温度 温控 temp temperature',
              '位置 position pos', '压力 pressure press', '通信 丢帧 uart can rx tx frame',
              '定时 中断 周期 jitter cycle cycles period tick time isr latency')
ROLES = {
    'command':'target ref reference command cmd request demand setpoint set desired',
    'target':'target desired setpoint', 'ramp':'command cmd ramp slew',
    'feedback':'meas measured actual fb fbk feedback sense sensor sample output value',
    'filtered':'filter filtered lpf average avg smooth', 'integrator':'integrator integral isum accum',
    'actuator':'iq duty pwm drive torque output out', 'limit':'limit sat saturated saturation clamp clipped max',
    'state':'state status mode stage', 'fault':'faults fault timeout overrun errors err dropped lost',
    'sequence':'sequence seq count samples counter tick', 'supply':'vbus bus supply battery',
    'raw':'raw adc unfiltered', 'timing':'period time cycles latency jitter duration elapsed'}
PARAMS={'gain','offset','gains','config','ki','kp','kd','coeff','calibration','scale'}


def rank(symbols, question, instance='', extra=()):
    words=project.parts(question)
    labels=set(extra)
    for group in QUANTITIES:
        items=group.split()
        if any(k in words or (not k.isascii() and k in question) for k in items):
            labels.update(items)
    if not labels:
        labels=words
    groups={}
    for s in symbols:
        name=s['name']
        if instance and name!=instance and not name.startswith(instance+'.'):
            continue
        tokens=project.parts(name)
        leaf=project.parts(name.rsplit('.',1)[-1])
        relevant=tokens&labels
        for role, aliases in {'signal':'',**ROLES}.items():
            matches=tokens&set(aliases.split())
            if role=='signal':
                if not relevant:
                    continue
            elif not matches or (role in {'command','target','ramp','feedback','filtered','integrator','raw'} and not relevant):
                continue
            if role=='feedback' and tokens & set(ROLES['command'].split()):
                continue
            score=6*bool(relevant)+4*bool(leaf&labels)+3*bool(leaf&matches)+2*bool(s['type'])
            score-=6*bool(tokens&PARAMS)+name.count('.')*0.25
            if role!='limit':
                score-=5*bool(tokens&set(ROLES['limit'].split()))
            if role=='actuator':
                score+=4*bool(leaf&{'iq','duty','pwm','torque','out'})
            groups.setdefault(role,[]).append((score,s,sorted(matches|relevant)))
    for group in groups.values():
        group.sort(key=lambda x:(-x[0],x[1]['name']))
    return groups


def references(root,folders,names,pointers=None):
    root=root.resolve(strict=True)
    refs={k:[] for k in names}
    roots={k.split('.')[0] for k in names}
    pointers=pointers or {}
    io.require(all(k.isidentifier() and v in roots for k,v in pointers.items()),'unverified pointer mapping')
    warnings=[]
    for dirname in dict.fromkeys(folders or ['.']):
        folder=(root/dirname).resolve(strict=True)
        io.require(folder.is_relative_to(root) and folder.is_dir(),'invalid source directory')
        for path in project.inventory(folder):
            if path.suffix.lower() not in project.SOURCE:
                continue
            try:
                txt=project.text(path)
            except (ValueError,OSError) as exc:
                warnings.append([path.name,str(exc)])
                continue
            if not any(r in txt for r in roots|set(pointers)):
                continue
            code=re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"',
                        lambda m:re.sub('[^\n]',' ',m.group()),txt,flags=re.S)
            function=None
            for i,original in enumerate(code.splitlines(),1):
                line=original
                for alias,root_name in pointers.items():
                    line=re.sub(r'\b'+re.escape(alias)+r'\s*->\s*',root_name+'.',line)
                func=re.match(r'^(?:[\w*]+\s+)+([a-zA-Z_]\w*)\s*\([^;]*$',line)
                if func:
                    function=func[1]
                if line.startswith('}'):
                    function=None
                for m in project.PATH.finditer(line):
                    symbol=re.sub(r'\s','',m[0])
                    if symbol not in refs:
                        continue
                    tail=line[m.end():]
                    assignment=bool(re.match(r'\s*(?:[+*/&|^-]?=(?!=)|\+\+|--)',tail))
                    links=[re.sub(r'\s','',x[0]) for x in project.PATH.finditer(tail) if assignment]
                    refs[symbol].append(dict(file=path.relative_to(root).as_posix(),line=i,
                        function_hint=function,write=assignment,expression=original.strip()[:240],
                        mapped_pointer=line!=original,
                        dependencies=[s for s in links if s in refs][:8]))
                    refs[symbol].sort(key=lambda x:not x['write'])
                    del refs[symbol][4:]
    return refs,warnings


def recommend(root,elf,settings):
    root=root.resolve(strict=True)
    elf=(root/elf).resolve(strict=True)
    io.require(elf.is_relative_to(root),'choose project ELF')
    probe=settings.get('probe',{})
    data=elf_symbols.lookup(elf,bounds=probe.get('sram'))
    expected=settings.get('expected_sha256')
    io.require(not expected or expected==data['elf_sha256'],'different ELF build')
    groups=rank(data['symbols'],settings['question'],settings.get('instance',''),settings.get('aliases',[]))
    io.require('signal' in groups,'no primary quantity, specify aliases or instance')
    overrides=settings.get('select',{})
    io.require(set(overrides)<=set(groups),'unknown selection role')
    info=settings.get('metadata',{})
    names={s['name'] for group in groups.values() for _,s,_ in group[:8]}|set(overrides.values())
    refs,warnings=references(root,settings.get('source_dirs'),names,settings.get('pointers'))
    report=dict(question=settings['question'],elf_sha256=data['elf_sha256'],machine=data['machine'],
                locations=refs,warnings=warnings,roles={},ambiguous=[],missing=[],metadata=info,
                limitations=['Source locations are lexical hints. Check build revision, aliases, scaling and update tasks.',
                             'This offline selection does not verify board firmware.'])
    selected={}
    for role,group in groups.items():
        chosen=overrides.get(role)
        pool=[(score+(2 if any(x['write'] for x in refs[s['name']]) else 0),s,reasons)
              for score,s,reasons in group if s['name'] in refs]
        pool.sort(key=lambda x:-x[0])
        matches=[s for score,s,_ in pool if s['name']==chosen] if chosen else [s for score,s,_ in pool if score==pool[0][0]]
        io.require(matches,f'unknown override for {role}')
        decision=matches[0] if len(matches)==1 and matches[0]['type'] else None
        report['roles'][role]=dict(choice=decision and decision['name'],candidates=[dict(s,reason=r) for _,s,r in pool[:5]])
        if not decision:
            report['ambiguous'].append(role)
        elif len(selected)<12:
            selected[decision['name']]=decision['type']
    required=settings.get('required_roles')
    if required is None:
        required=['command','feedback'] if re.search('跟踪|tracking|闭环',settings['question'],re.I) else ['signal']
    report['missing']=sorted(set(required)-set(groups))
    report['unresolved']=sorted(set(required)&set(report['ambiguous']))
    report['selected']=selected
    report['needs_review']=[k for k in selected if not all(info.get(k,{}).get(f) is not None for f in ('unit','scale','update_hz','source'))]
    report['flow']=flow.trace(root,settings,names)
    report['strategy']=flow.rounds(report,settings,required)
    if selected and probe and not report['strategy']['blocked']:
        rounds=report['strategy']['rounds']
        if rounds:
            selected={k:selected[k] for k in rounds[0]['signals'] if k in selected}
        if not selected:
            return report
        profile=dict(probe,symbols=selected,units={k:info[k]['unit'] for k in selected if info.get(k,{}).get('unit')})
        report['plan']=jlink_reader.plan_for(elf,profile)
        io.require(report['plan']['elf_sha256']==data['elf_sha256'],'ELF changed')
        report['profile']=profile
    return report


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('project',type=Path)
    cli.add_argument('elf',type=Path)
    cli.add_argument('settings',type=Path)
    cli.add_argument('--out',required=True,type=Path)
    args=cli.parse_args()
    try:
        result=recommend(args.project,args.elf,io.load(args.settings))
        args.out.mkdir(parents=True,exist_ok=False)
        for name in ('profile','plan'):
            if name in result:
                io.save(args.out/f'draft-{name}.json',result.pop(name))
        io.save(args.out/'selection.json',result)
        print(io.encode({k:result[k] for k in ['selected','ambiguous','missing','needs_review']}))
    except (OSError,TypeError,KeyError,ValueError) as exc:
        cli.error(str(exc))
