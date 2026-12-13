"""Rank evidence for explicit diagnostic hypotheses over repeated trials."""
import argparse
from pathlib import Path

if __package__:
    from . import diagnose, trial_io as t
else:
    import diagnose, trial_io as t


def evaluate(rule, pair, side):
    group, key = rule['metric']
    threshold = rule['threshold']
    t.require(t.number(threshold) and rule['when'] in ('above','below'), 'invalid rule')
    item = pair['metrics'].get(group,{}).get(key,{})
    value = item.get(side)
    observed = None if not t.number(value) else (value>threshold if rule['when']=='above' else value<threshold)
    return dict(rule=rule, value=value, observed=observed)


def investigate(root):
    spec, evidence = t.check(root,'analysis')
    task = spec['diagnosis']
    comp = t.load(root/'analysis/comparisons.json')
    findings = []
    for i,pair in enumerate(comp['results'],1):
        if not pair['comparable']:
            findings.append(dict(run=i,state='incomparable',reason=pair['reason']))
            continue
        base = diagnose.diagnose(root/'run-0',task)
        current = diagnose.diagnose(root/f'run-{i}',task)
        ranked = []
        for hypothesis in current['hypotheses']:
            check = hypothesis['check']
            rules = task.get('rules',{}).get(check,[])
            before = [evaluate(r,pair,'before') for r in rules]
            after = [evaluate(r,pair,'after') for r in rules]
            votes = [v['observed'] for v in after]
            if not votes or None in votes or hypothesis['needs_sync']:
                state = 'insufficient'
            elif all(votes):
                state = 'supported'
            elif any(votes):
                state = 'mixed'
            elif all(v['observed'] is True for v in before):
                state = 'symptom_cleared'
            else:
                state = 'counterevidence'
            ranked.append(dict(hypothesis,state=state,before=before,after=after))
        priority = ['supported','mixed','insufficient','symptom_cleared','counterevidence']
        ranked.sort(key=lambda item:priority.index(item['state']))
        missing = list(dict.fromkeys(k for h in ranked if h['state'] in priority[:3] for k in h['missing']))
        next_step = 'recapture' if missing or any(h['state'] in ('mixed','insufficient') for h in ranked) else 'review'
        findings.append(dict(run=i,state=next_step,hypotheses=ranked,missing=missing,
                             baseline_events=base['facts']['events'],events=current['facts']['events'],
                             budget=current.get('budget'),channels=current['recapture']))
    return dict(experiment_id=spec['experiment_id'],evidence=evidence,root_cause='unconfirmed',runs=findings)


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('trial',type=Path)
    a = cli.parse_args()
    try:
        t.save(a.trial/'findings.json',investigate(a.trial))
    except (OSError,ValueError,KeyError,TypeError) as exc:
        cli.error(str(exc))
