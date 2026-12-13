"""Portable trial v1 reader. Keep the identical local copies independent."""
import hashlib
import json
import math
from pathlib import Path

FILES = ('origin.json','quality.json','samples.csv','metrics.json')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load(path):
    def unique(pairs):
        data = dict(pairs)
        require(len(data)==len(pairs), 'duplicate key')
        return data
    doc = json.loads(path.read_text('utf-8-sig'),object_pairs_hook=unique)
    json.dumps(doc,allow_nan=False)
    return doc


def save(path, data):
    with path.open('x', encoding='utf8') as out:
        out.write(json.dumps(data,ensure_ascii=False,allow_nan=False,indent=2)+'\n')


def number(v):
    return type(v) in (float,int) and math.isfinite(v)


def check(root, through='inputs'):
    root = Path(root).resolve(strict=True)
    spec = load(root/'trial.json')
    require(spec['format']=='embedded-trial-v1' and spec['environment'] in ('host','simulation','board'),
            'unsupported trial or environment')
    cfg = spec['comparison']
    runs = cfg['runs']
    require(2<=len(runs)<=32 and len(runs)==len(spec['records']), 'run count mismatch')
    evidence = {'trial.json':sha(root/'trial.json')}
    for i,(run,record) in enumerate(zip(runs,spec['records'])):
        require(run['review']==f'run-{i}', 'unexpected run directory')
        source = root/run['review']
        for k in FILES:
            path = source/k
            require(path.resolve().is_relative_to(root) and sha(path)==record[k], f'changed run {i} {k}')
        origin = load(source/'origin.json')
        require(origin['samples_sha256']==record['samples.csv'], 'review sample mismatch')
        env = origin['profile'].get('environment') or origin.get('recording',{}).get('environment')
        require(env==spec['environment'] or (not env and spec['environment']!='board'), 'environment mismatch')
        if spec['environment']=='board':
            require(run.get('identity_evidence','').strip() and run.get('session_id')==origin['profile']['session_id'],
                    'different capture session or no board evidence')
            require(isinstance(run.get('elf_sha256'),str) and len(run['elf_sha256'])==64 and
                    all(c in '0123456789abcdef' for c in run['elf_sha256']), 'board requires ELF SHA-256')
    if through=='inputs':
        return spec,evidence
    require(load(root/'cases.json')==cfg,'changed comparison profile')
    receipt = load(root/'analysis/receipt.json')
    require(sha(root/'cases.json')==receipt['config_sha256'] and
            sha(root/'analysis/comparisons.json')==receipt['comparisons_sha256'], 'changed comparison')
    comp = load(root/'analysis/comparisons.json')
    require(comp['config']==cfg and len(comp['results'])==len(runs)-1,'comparison configuration mismatch')
    for i,pair in enumerate(comp['results'],1):
        if pair['comparable']:
            for info,j in [(pair['baseline'],0),(pair['candidate'],i)]:
                run = runs[j]
                require(info['sha256']==spec['records'][j]['samples.csv'] and info['build']==run['build']
                        and info['condition']==run['condition'], 'pair identity mismatch')
            require(sha(root/f'analysis/pair-{i}/aligned.csv')==pair['aligned_sha256'], 'changed alignment')
            require(load(root/f'analysis/pair-{i}/comparison.json')==pair,'pair results changed')
    evidence['analysis/comparisons.json']=sha(root/'analysis/comparisons.json')
    for key,filename in [('analysis','findings.json'),('debug','regression.json')]:
        if through==key:
            return spec,evidence
        obj = load(root/filename)
        require(obj['evidence']==evidence and obj['experiment_id']==spec['experiment_id'],f'stale {filename}')
        evidence[filename]=sha(root/filename)
    require(through=='testing','unknown stage')
    return spec,evidence
