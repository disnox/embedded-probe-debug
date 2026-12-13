"""Plot sealed J-Link recordings with the existing Style B renderer, entirely offline."""

import csv
from pathlib import Path

if __package__:
    from . import trace_io as io, waveform_capture as wc, plot_waveforms
else:
    import trace_io as io, waveform_capture as wc, plot_waveforms


def check_source(root, session, name, key):
    path = root / name
    io.require(wc.raw_digest(path) == session.get(key), f'{name} digest mismatch')
    return path


def sparse_csv(path, stamps, names, ends, values):
    """Keep read midpoints and blanks. Never shift sequential words onto the group timestamp."""
    clocks = {k: [] for k in names}
    with stamps.open(newline='', encoding='utf-8') as src, path.open('x', newline='', encoding='utf-8') as dst:
        reader, writer = csv.reader(src), csv.writer(dst)
        io.require(next(reader, None) == names, 'incorrect HPM channel order')
        writer.writerow(['time_s', *names])
        previous = 0
        for i, (end, row) in enumerate(zip(ends, reader, strict=True)):
            for name, raw in zip(names, row, strict=True):
                t = wc.finite(raw)
                io.require(previous < t <= end, 'invalid per-word midpoint')
                clocks[name].append(t)
                writer.writerow([t, *(values[k][i] if k == name else '' for k in names)])
                previous = t
            previous = end
    return clocks


def plot(root: Path, out: Path, view=None, font=None):
    status = io.load(root/'status.json')
    io.require(status.get('state') == 'sealed', 'need a sealed recording')
    profile = io.load(check_source(root, status, 'profile.json', 'profile_sha256'))
    csv_path = check_source(root, status, 'samples.csv', 'raw_sha256')
    names = status['config']['names']
    io.names_ok(names)
    io.require(profile['session_id'] == status['session_id'] and set(profile['signals']) == set(names),
               'mismatched profile')
    clock = {'column': 'time_s', 'source': status['clock'], 'unit': 's', 'label': '时间',
             'max_gap_s': profile['max_gap_s']}
    ends, values = wc.read_capture(csv_path, clock, names)
    io.require(len(ends) == status['total'], 'incorrect session length')
    out.mkdir(parents=True, exist_ok=False)
    asynchronous = 'midpoints_sha256' in status
    if asynchronous:
        check_source(root, status, 'plan.json', 'plan_sha256')
        stamps = check_source(root, status, 'midpoints.csv', 'midpoints_sha256')
        csv_path = out/'async.csv'
        clocks = sparse_csv(csv_path, stamps, names, ends, values)
        clock['source'] += ' / sequential word midpoint'
    else:
        io.require(not (root/'midpoints.csv').exists() and 'sample_basis' not in status,
                   'missing HPM timestamp binding')
        clocks = dict.fromkeys(names, ends)
    cfg = io.load(view) if view else {'panels': [
        {'label': k.rsplit('.', 1)[-1], 'unit': profile['signals'][k]['unit'], 'title': k,
         'style': 'points' if asynchronous else 'line_points', 'series': [{'column': k, 'label': k.split('.')[-1]}]}
        for k in names]}
    capture = {'time': clock, 'mode': 'continuous', 'loss': 'unknown',
               'required_columns': [] if asynchronous else names}
    reports = {k: wc.capture_coverage(dict(capture, required_columns=[k]), clocks[k], {k: values[k]})
               for k in names}
    io.save(out/'coverage.json', reports)
    io.save(out/'capture.json', capture)
    io.save(out/'view.json', cfg)
    plot_waveforms.render(cfg, csv_path, out/'overview', None, font, capture=capture)
    io.save(out/'bundle.json', {'style': 'B', 'session_id': status['session_id'],
            'source_sha256': status['raw_sha256'], 'midpoints_sha256': status.get('midpoints_sha256'),
            'sha256': {ext: wc.raw_digest(out/f'overview.{ext}') for ext in ('png', 'svg', 'csv')}})
