"""Inspect shared sampling status or export existing chart history via EmberProbe's official CLI."""

import argparse
import csv
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import re
import subprocess

if __package__:
    from . import trace_io as io
    from .waveform_capture import raw_digest
else:
    import trace_io as io
    from waveform_capture import raw_digest


STATUS_KEYS = ('running', 'intentEnabled', 'starting', 'canRead', 'mode', 'intervalMs')
MAX_CSV = 64*1024*1024


def _call(scripts, workspace, out, label, receipt, export=None):
    script = scripts/('sampling.js' if export is None else 'read.js')
    io.require(script.is_file(), f'missing official tool {script.name}')
    args = ['node', str(script), '--workspace', str(workspace)]
    if export is None:
        args.append('--status')
    else:
        panel, seconds, target = export
        io.require(not target.exists() and not target.is_symlink(), 'refuse existing CSV')
        args += ['--export-csv', '--panel', str(panel), '--last', str(seconds),
                 '--output', target.relative_to(workspace).as_posix()]
    stdout, stderr = out/(label+'.json'), out/(label+'.stderr.log')
    entry = {'operation': label, 'script': script.name, 'script_sha256': raw_digest(script)}
    receipt['calls'].append(entry)
    with stdout.open('xb') as log, stderr.open('xb') as err:
        try:
            proc = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=log, stderr=err,
                                  timeout=60, check=False, shell=False)
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f'{label} timed out, inspect the Bridge state') from exc
    entry.update(returncode=proc.returncode, stdout_sha256=raw_digest(stdout), stderr_sha256=raw_digest(stderr))
    if proc.returncode:
        try:
            entry['error_code'] = io.load(stderr)['error']['code']
        except (KeyError, TypeError, ValueError):
            pass
        raise ValueError(f"{label} failed, inspect {stderr.name}")
    result = io.load(stdout)
    io.require(isinstance(result, dict) and result.get('ok') is not False and 'error' not in result,
               f'invalid {label} reply')
    if result.get('firmwareConsistency') == 'mismatch':
        receipt['limitations'].append('固件一致性报告不匹配，请核对构建与目标。')
    return result


def _status(result):
    fields = {k: result[k] for k in STATUS_KEYS if k in result}
    for key in STATUS_KEYS[:4]:
        if key in fields:
            io.require(type(fields[key]) is bool, f'invalid sampling state {key}')
    if 'mode' in fields:
        io.require(isinstance(fields['mode'], str) and fields['mode'].strip(), 'invalid sampling mode')
    if 'intervalMs' in fields:
        io.positive(fields['intervalMs'])
    return fields


def _stamp(value):
    if type(value) in (float, int) and math.isfinite(value):
        return datetime(1970, 1, 1, tzinfo=timezone.utc)+timedelta(milliseconds=value)
    io.require(isinstance(value, str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{3}(?:\d{3})?)?Z', value),
               'expected UTC timestamps with Z')
    return datetime.fromisoformat(value[:-1]+'+00:00')


def _csv(path):
    io.require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= MAX_CSV,
               'expected nonempty CSV up to 64 MiB')
    digest = raw_digest(path)
    first = prev = None
    longest = 0
    count = 0
    with path.open(encoding='utf-8-sig', newline='') as src:
        reader = csv.reader(src, strict=True)
        header = next(reader, [])
        io.require(len(header) >= 2 and header[0] == 'time' and len(set(header)) == len(header),
                   'expected time and unique chart columns')
        fields = header[1:]
        io.require(all(k and k.isprintable() for k in fields), 'invalid variable names')
        present = [0]*len(fields)
        for row in reader:
            io.require(len(row) == len(header), 'invalid CSV row width')
            instant = _stamp(row[0])
            if prev is not None:
                io.require(prev < instant, 'duplicate or decreasing UTC time')
                longest = max(longest, (instant-prev).total_seconds())
            else:
                first = row[0]
            prev, last = instant, row[0]
            count += 1
            for i, value in enumerate(row[1:]):
                if value.strip():
                    io.require(math.isfinite(float(value)), 'non-finite chart value')
                    present[i] += 1
    io.require(count and any(present), 'no chart measurements in exported range')
    io.require(raw_digest(path) == digest, 'export changed during inspection')
    return {'file': path.name, 'raw_sha256': digest, 'rows': count, 'first_utc': first, 'last_utc': last,
            'max_gap_s': longest if count > 1 else None, 'valid': dict(zip(fields, present))}


def _check_export(meta, target, receipt):
    notes = receipt['limitations']
    io.require(meta.get('type') == 'csvExport' and isinstance(meta.get('output'), str) and
               Path(meta['output']).resolve() == target, 'unexpected CSV export path or response type')
    csv_info = receipt['csv'] = _csv(target)
    if 'panelId' in meta:
        io.require(type(meta['panelId']) is int and meta['panelId'] == receipt['panel'], 'panelId mismatch')
    else:
        notes.append('导出回执未提供面板编号，需用原面板核对。')
    rows = meta.get('rowCount', meta.get('rows'))
    if rows is None:
        notes.append('导出回执未提供行数。')
    else:
        io.require(type(rows) is int and rows == csv_info['rows'], 'rowCount mismatch')
    if csv_info['rows'] < 2 or min(csv_info['valid'].values()) < 2:
        notes.append('部分通道不足两个有效观测点。')
    if meta.get('partial') or meta.get('variableErrors'):
        notes.append('扩展报告部分变量不可用。')
    truncated = meta.get('historyTruncated')
    if truncated is not False:
        notes.append('历史已截断。' if truncated is True else '未确认历史截断状态。')
    receipt['historyTruncated'] = truncated
    first, last = _stamp(csv_info['first_utc']), _stamp(csv_info['last_utc'])
    for key, actual in [('from', first), ('to', last), ('firstTimestampMs', first), ('lastTimestampMs', last)]:
        if key in meta and meta[key] is not None:
            io.require(abs((_stamp(meta[key])-actual).total_seconds()) <= .001, f'{key} time mismatch')
    resolved = meta.get('requestedRange', {}).get('resolvedUtc', {})
    if 'from' in resolved and 'to' in resolved:
        a, b = _stamp(resolved['from']), _stamp(resolved['to'])
        io.require(abs((b-a).total_seconds()-receipt['last_s']) <= .001 and a <= first <= last <= b,
                   'export outside requested time interval')
        csv_info.update(leading_gap_s=(first-a).total_seconds(), trailing_gap_s=(b-last).total_seconds())
    else:
        notes.append('缺少请求窗口的 UTC 边界。')


def run(operation, tools, workspace, out, *, panel=None, last=None):
    """New output directory only. An export is always relative to the verified project."""
    io.require(operation in ('status', 'export'), 'use status or export')
    root = Path(workspace).resolve(strict=True)
    scripts = Path(tools).resolve(strict=True)/'scripts'
    io.require(root.is_dir() and scripts.is_dir(), 'expected project and mcu-variables directories')
    if operation == 'export':
        io.require(type(panel) is int and 1 <= panel <= 1000, 'panel must be 1..1000')
        io.positive(last)
        out = (root/Path(out)).resolve()
        io.require(root in out.parents and out.relative_to(root).as_posix().strip() == out.relative_to(root).as_posix(),
                   'choose a new output directory inside the project')
    else:
        io.require(panel is None and last is None, 'status does not accept a range or panel')
        out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    receipt = {'operation': operation, 'state': 'failed', 'calls': [], 'limitations': [],
               'coverage': 'unverified', 'sampling_data_confirmed': False}
    try:
        first = _call(scripts, root, out, 'before', receipt)
        before = receipt['before'] = _status(first)
        if not {'running', 'starting', 'canRead', 'mode'} <= before.keys():
            receipt['limitations'].append('共享状态字段不足，无法核对采样开关、启动状态、读取能力和采样模式。')
        if operation == 'export':
            receipt.update(panel=panel, last_s=last)
            target = out/'history.csv'
            try:
                meta = _call(scripts, root, out, 'export', receipt, (panel, last, target))
                _check_export(meta, target, receipt)
            finally:
                after = receipt['after'] = _status(_call(scripts, root, out, 'after', receipt))
                receipt['same_status_fields'] = before == after
                if before != after:
                    receipt['limitations'].append('两次状态快照不同，请核对原会话，不自动恢复或重试。')
        receipt['state'] = 'inconclusive' if receipt['limitations'] else ('queried' if operation == 'status' else 'exported')
    except (ValueError, TypeError, OSError, OverflowError, AttributeError, csv.Error) as error:
        receipt['error'] = str(error)
    finally:
        io.save(out/'receipt.json', receipt)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(required=True, dest='operation')
    for op in ('status', 'export'):
        p = sub.add_parser(op, allow_abbrev=False)
        p.add_argument('--tools', type=Path, required=True, help='trusted official mcu-variables directory')
        p.add_argument('--workspace', type=Path, required=True)
        p.add_argument('--out', type=Path, required=True, help='new folder (relative to project for export)')
        if op == 'export':
            p.add_argument('--panel', type=int, required=True)
            p.add_argument('--last', type=float, required=True, help='last seconds of existing history')
    try:
        result = run(**vars(parser.parse_args(argv)))
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(io.encode(result))
    return {'failed': 1, 'inconclusive': 2}.get(result['state'], 0)


if __name__ == '__main__':
    raise SystemExit(main())
