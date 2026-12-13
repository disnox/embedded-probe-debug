"""Connect measured facts to source locations, falsifiable checks and a recapture budget."""
import argparse
from pathlib import Path

if __package__:
    from . import acquisition, trace_io as io, waveform_capture as wc
else:
    import acquisition, trace_io as io, waveform_capture as wc


CHECKS={
    'tracking':('给定斜坡或执行限幅','对照斜坡前后指令、限幅标志和同步反馈。未出现限幅时查传感器与任务更新时间。',
                ['target','command','feedback','actuator','limit']),
    'oscillation':('闭环振荡或采样混叠','核对主频与采样率的关系，用独立时基提高采样率复测，检查峰值是否移动。',
                   ['command','feedback','raw','filtered','actuator']),
    'frozen':('采集停滞或任务没有更新','同时观察帧号和任务计数。两者递增时检查量化和稳定输入。',['sequence','state','raw']),
    'timing':('采集调度延迟或中断负载','比较设备周期计数和主机到达时间，分离算法耗时与传输积压。',['sequence','timing']),
    'fault':('输入越界、状态跳变或记录不全','按故障前后状态、首次错误和复位原因核对日志。事后状态无法确认首次原因。',
             ['raw','state','fault','supply','sequence']),
    'communication':('帧丢失或解码偏差','比较发送与接收序号和原始字节。序号连续时检查回绕、缩放与解析。',['sequence','fault','timing'])}


def diagnose(root, task, selection=None):
    metrics=io.load(root/'metrics.json')
    quality=io.load(root/'quality.json')
    origin=io.load(root/'origin.json')
    digest=wc.raw_digest(root/'samples.csv')
    io.require(digest==origin['samples_sha256']==metrics['raw_sha256']==quality['samples_sha256'],
               'review does not match measured samples')
    classes=list(task.get('checks',[]))
    if quality['restrictions'] and 'timing' not in classes:
        classes.append('timing')
    for name in metrics['event_counts']:
        symptom='frozen' if name=='连续等值' else 'timing' if '间隔' in name else 'fault'
        if symptom not in classes:
            classes.append(symptom)
    io.require(all(c in CHECKS for c in classes),'unknown diagnostic check')
    capture=origin.get('recording',{})
    elf=task.get('recorded_elf_sha256')
    if selection and elf:
        io.require(elf==selection['elf_sha256'],'different recorded build')
    roles=task.get('signals',{})
    io.require(set(roles.values())<=set(metrics['signals']),'unknown measured channel')
    facts=dict(samples=metrics['samples'],sha256=digest,events=metrics['events'][:20],
               timing=quality['timing'],skew_max_s=quality['skew_max_s'],limitations=quality['restrictions'],
               values={k:metrics['signals'][v] for k,v in roles.items()})
    tests=[]
    requested=[]
    for check in classes:
        hypothesis,action,needs=CHECKS[check]
        missing=[r for r in needs if r not in roles]
        requested.extend(needs)
        tests.append(dict(check=check,hypothesis=hypothesis,discriminator=action,missing=missing,
                          needs_sync=check in {'tracking','oscillation'} and not quality['synchronous_comparison']))
    suggested={}
    for role in dict.fromkeys(requested):
        choice=(selection or {}).get('roles',{}).get(role,{}).get('choice')
        suggested[role]=dict(measured=roles.get(role),candidate=choice,
                             source=(selection or {}).get('locations',{}).get(choice,[]))
    result=dict(facts=facts,hypotheses=tests,recapture=suggested,session_id=capture.get('session_id'),
                source_build='declared match' if selection and elf else 'unverified',verdict='undetermined')
    if 'budget' in task:
        budget=dict(task['budget'],channels=len(suggested) or len(roles))
        if any(c in ('tracking','oscillation') for c in classes):
            budget['synchronous']=True
        result['budget']=acquisition.budget(budget)
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('review',type=Path)
    cli.add_argument('task',type=Path)
    cli.add_argument('--selection',type=Path)
    cli.add_argument('--out',type=Path,required=True)
    args=cli.parse_args()
    try:
        result=diagnose(args.review,io.load(args.task),io.load(args.selection) if args.selection else None)
        with args.out.open('x',encoding='utf8') as f:
            f.write(io.encode(result,2)+'\n')
    except (OSError,ValueError,TypeError,KeyError) as exc:
        cli.error(str(exc))
