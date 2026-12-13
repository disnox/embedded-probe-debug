"""Inspect an embedded project and rank ELF variable candidates offline. No build or device I/O."""

import argparse
import os
from pathlib import Path
import re
import shutil
import xml.etree.ElementTree as ET

if __package__:
    from . import elf_symbols, trace_io as io
else:
    import elf_symbols
    import trace_io as io


CONFIGS = {'.uvprojx': 'Keil', '.uvproj': 'Keil', '.ewp': 'IAR', '.ioc': 'STM32CubeMX',
           '.cproject': 'Eclipse CDT', 'cmakelists.txt': 'CMake', 'makefile': 'Make',
           'cmakecache.txt': 'CMake cache', 'board.cmake': 'CMake board',
           'compile_commands.json': 'compilation database'}
SOURCE = {'.c', '.h', '.cpp', '.hpp', '.cc', '.cxx'}
LINKER = {'.sct', '.icf', '.ld', '.lds'}
TOOLS = ('JLinkExe', 'JLink', 'JLinkGDBServerCL', 'openocd', 'arm-none-eabi-gdb',
         'arm-none-eabi-gcc', 'riscv32-unknown-elf-gcc', 'riscv32-unknown-elf-gdb',
         'riscv-none-elf-gcc', 'riscv-none-elf-gdb', 'node')


def inventory(root):
    for folder, dirs, files in os.walk(root):
        base = Path(folder)
        dirs[:] = sorted(d for d in dirs if d not in {'.git', '.venv', 'node_modules', '.svn'}
                         and (base/d).resolve() == base/d)
        for name in sorted(files):
            path = base/name
            if not path.is_symlink() and path.is_file():
                yield path


def text(path):
    if path.stat().st_size > 4 * 1024**2:
        raise ValueError('over 4 MiB')
    data = path.read_bytes()
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return data.decode('gb18030')


def config(kind, raw):
    """Keep target-specific values together. Treat paths and build commands as opaque text."""
    result = {'format': kind}
    if kind in ('Keil', 'IAR', 'Eclipse CDT'):
        io.require('<!DOCTYPE' not in raw and '<!ENTITY' not in raw, 'XML declarations with DTD disabled')
        tree = ET.fromstring(raw)
        for elem in tree.iter():
            elem.tag = elem.tag.split('}')[-1]
        targets = []
        if kind == 'Keil':
            for t in tree.iter('Target'):
                values = {k:t.findtext('.//'+k) for k in ('TargetName','Device','Cpu','OutputDirectory',
                                                          'OutputName','ScatterFile','ToolsetName')}
                targets.append({k:v.strip() for k,v in values.items() if v and v.strip()})
        elif kind == 'IAR':
            for t in tree.findall('./configuration'):
                row = {'name':t.findtext('name')}
                for opt in t.iter('option'):
                    key = opt.findtext('name')
                    if key in {'OGChipSelectEditMenu','GBECoreSlave','IlinkIcfFile','IlinkOutputFile',
                               'ExePath','GDevice'} and opt.findtext('state'):
                        row[key] = opt.findtext('state')
                targets.append(row)
        else:
            if 'com.st.stm32cube' in raw:
                result['format'] = 'STM32CubeIDE'
            for t in tree.iter('configuration'):
                row = {k:t.get(k) for k in ('name','artifactName','artifactExtension') if t.get(k)}
                for opt in t.iter('option'):
                    key = opt.get('superClass','').lower()
                    if opt.get('value') and any(word in key.split('.option.')[-1] for word in ('mcu','cpu','linker.script')):
                        row[key.split('.option.')[-1]] = opt.get('value')
                if row:
                    targets.append(row)
        result['targets'] = targets
    elif kind == 'CMake board':
        # Literal hints only. Multiple conditional branches may define the same key.
        fields = r'(?:SOC|ARCH|BOARD_PART|MCU|BOOT_MODE|(?:RAM|ILM|DLM|FLASH)_(?:ORIGIN|LENGTH))'
        literal = rf'^\s*set\s*\(\s*((?:\w+_)?{fields})\s+"?([\w.+/-]+)"?\s*\)'
        for key, value in re.findall(literal, raw, re.M | re.I):
            result.setdefault('literals',{}).setdefault(key,[]).append(value)
    elif kind == 'CMake cache':
        keys = ('CMAKE_PROJECT_NAME','CMAKE_BUILD_TYPE','CMAKE_SYSTEM_PROCESSOR','CMAKE_C_COMPILER',
                'CMAKE_CXX_COMPILER','CMAKE_GENERATOR','BOARD','SOC','MCU','ARCH')
        for key, value in re.findall(r'^(\w+):\w+=([^\r\n]+)',raw,re.M):
            if key in keys:
                result[key] = value.replace('\\','/').split('/')[-1] if key.endswith('_COMPILER') else value
    else:
        if kind == 'STM32CubeMX':
            result['target'] = dict(re.findall(r'^(Mcu\.(?:Name|CPN|Family)|ProjectManager\.(?:ProjectName|TargetToolchain)|board)=(.+?)\s*$', raw, re.M))
        else:
            clean = re.sub(r'(?m)^\s*#.*$', '', raw)
            patterns = {'target':r'(?:\badd_executable\s*\(\s*|^\s*TARGET\s*:?=\s*)["\']?([\w.$+{}-]+)',
                        'cpu':r'-mcpu[ =]+([\w.+-]+)', 'linker':r'(?:-T\s*|LDSCRIPT\s*:?=\s*)["\']?([^\s"\')]+\.ld\b)',
                        'defines':r'-D((?:STM32|HC32|GD32|AT32|CH32|NRF|LPC|MK[0-9])\w+)',
                        'project':r'^\s*project\s*\(\s*["\']?([\w.$+{}-]+)',
                        'isa':r'-march[ =]+([\w.+-]+)', 'abi':r'-mabi[ =]+([\w.+-]+)',
                        'compiler':r'((?:arm-none-eabi|riscv(?:32|64)?-(?:unknown-|none-)?elf)-(?:gcc|g\+\+)|armclang|iccarm)(?!\w)'}
            for key, pattern in patterns.items():
                values = sorted(set(re.findall(pattern, clean, re.M|re.I)))
                if values:
                    result[key] = values[:20]
    return result


# Short cross-language hints for candidate discovery. The caller verifies semantics in source.
GROUPS = ('速度 转速 speed spd rpm velocity vel', '给定 目标 设定 指令 reference ref cmd command set setpoint target demand',
          '反馈 实际 实测 measured feedback fb fbk actual meas sample output', '交轴 q轴 iq q', '直轴 d轴 id d',
          '电流 current curr cur iq id ia ib ic', '电压 voltage volt vbus', '温度 temperature temp',
          'a相 ia', 'b相 ib', 'c相 ic',
          '采样 sample samples sampling', '计数 序号 count cnt counter samples sequence seq',
          '位置 position pos', '转矩 扭矩 torque tq', '角度 angle theta', '状态 state status',
          '故障 错误 fault faults error err', '母线 bus vbus', '占空比 duty', '限幅 limit saturation sat')
ALIASES = [frozenset(group.split()) for group in GROUPS]
WORD = re.compile(r'[A-Za-z]+|[0-9]+|[\u4e00-\u9fff]+')
PATH = re.compile(r'\b[A-Za-z_]\w*(?:[ \t]*\.[ \t]*[A-Za-z_]\w*)*')


def parts(name):
    split = re.sub('([A-Z])([A-Z][a-z])',r'\1 \2',name)
    return set(WORD.findall(re.sub('([a-z])([A-Z])', r'\1 \2', split).lower()))


def search(root, sources, symbols, queries, warnings):
    by_name = {s['name']:s for s in symbols}
    refs = {name:[] for name in by_name}
    roots = {name.partition('.')[0] for name in refs}
    for file in sources:
        rel = file.relative_to(root).as_posix()
        try:
            raw = text(file)
        except (OSError, ValueError) as exc:
            warnings.append([rel, str(exc)])
            continue
        if not any(name in raw for name in roots):
            continue
        # Keep line numbers, remove block comments and string literals from executable tokens.
        code = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"',
                      lambda m: re.sub(r'[^\n]', ' ', m.group()), raw, flags=re.S)
        for line_no,(line,original) in enumerate(zip(code.split('\n'), raw.split('\n')),1):
            for match in PATH.finditer(line):
                name = re.sub(r'\s', '', match.group())
                if name not in refs:
                    continue
                write = bool(re.match(r'\s*(?:[+*/&|^-]?=(?!=)|\+\+|--)', line[match.end():]))
                hit = dict(file=rel,line=line_no,assignment=write,text=original.strip()[:200])
                bucket = refs[name]
                if len(bucket) < 4 or (write and not bucket[-1]['assignment']):
                    bucket.append(hit)
                    bucket.sort(key=lambda h: not h['assignment'])
                    del bucket[4:]
    results = []
    for query in queries:
        key = query.strip().casefold()
        io.require(key, 'empty query')
        tokens = parts(query)
        groups = [g for g in ALIASES if any((t in key if not t.isascii() else t in tokens) for t in g)]
        hits = []
        for name,s in by_name.items():
            sample = refs[name]
            names = parts(name)
            reasons = []
            if key in name.casefold():
                reasons.append('symbol')
            if any(key in m.group(0).casefold() for r in sample
                   for m in re.finditer(r'//.*|/\*.*?\*/',r['text'])):
                reasons.append('source')
            matched = [sorted(g & names) for g in groups]
            if all(matched) and matched:
                reasons.extend(dict.fromkeys('/'.join(m) for m in matched))
            if reasons:
                # Rank measured values ahead of coefficients, limits and offsets with the same prefix.
                leaf = parts(name.rsplit('.',1)[-1])
                parameter = bool(names & {'gain','limit','config','scale','offset','off','max','min','slew','pos','neg'})
                observation = bool(names & {'sample','output','measured','actual','feedback','fb','fbk'})
                prefer_value = observation and not any('target' in g for g in groups)
                score = (name.casefold() == key, 'symbol' in reasons, all(matched) and bool(matched),
                         'source' in reasons, not parameter, sum(bool(g & leaf) for g in groups),
                         prefer_value, bool(sample and sample[0]['assignment']), -name.count('.'))
                hits.append((score,dict(s, evidence=reasons, locations=sample)))
        hits.sort(key=lambda h:h[0],reverse=True)
        results.append(dict(query=query, count=len(hits), candidates=[h[1] for h in hits[:8]]))
    return results


def inspect(root, elf=None, queries=(), bounds=None, expected=None, source_dirs=()):
    root = root.resolve(strict=True)
    io.require(root.is_dir(), 'expected project directory')
    info = dict(configurations=[], linker_files=[], images=elf_symbols.scan(root), warnings=[],
                on_path=[t for t in TOOLS if shutil.which(t)], board_firmware='unknown')
    selected = [(root/p).resolve(strict=True) for p in source_dirs]
    io.require(all(p.is_relative_to(root) and p.is_dir() for p in selected), 'select source directories under project root')
    sources = []
    for path in inventory(root):
        suffix = path.suffix.lower()
        rel = path.relative_to(root).as_posix()
        kind = CONFIGS.get(path.name.lower()) or CONFIGS.get(suffix)
        if kind:
            try:
                info['configurations'].append(dict(file=rel,**config(kind,text(path))))
            except (ValueError,OSError,ET.ParseError) as exc:
                info['warnings'].append([rel,str(exc)])
        elif suffix in LINKER:
            info['linker_files'].append(rel)
        elif suffix in SOURCE and (not selected or any(path.is_relative_to(p) for p in selected)):
            sources.append(path)
    if elf is None:
        io.require(not (queries or expected or bounds), 'select --elf first')
        return info
    image = (root/elf).resolve(strict=True)
    io.require(image.is_relative_to(root), 'select an image under the project root')
    data = elf_symbols.lookup(image, bounds=bounds)
    if expected is not None:
        io.require(data['elf_sha256'] == expected.lower(), 'ELF digest differs from build record')
    info.update(elf=image.relative_to(root).as_posix(), elf_sha256=data['elf_sha256'],
                machine=data['machine'], sram=data['sram'],
                writable_sections=data['writable_sections'], dwarf=data['dwarf'],
                compared_to_build=expected is not None, candidate_words=len(data['symbols']))
    if queries:
        info['source_dirs'] = [p.relative_to(root).as_posix() for p in selected] or ['.']
        info['matches'] = search(root,sources,data['symbols'],queries,info['warnings'])
    return info


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    cli.add_argument('root',type=Path)
    cli.add_argument('--elf',type=Path,help='image relative to project root')
    cli.add_argument('--query',action='append',default=[],help='repeat for each signal')
    cli.add_argument('--source-dir',action='append',default=[],help='limit source references to selected subtrees, repeatable')
    cli.add_argument('--sram',nargs=2,metavar=('START','END'))
    cli.add_argument('--expected-sha256',help='digest from an independent build record')
    args = cli.parse_args()
    try:
        print(io.encode(inspect(args.root,args.elf,args.query,args.sram,args.expected_sha256,args.source_dir),2))
    except Exception as exc:
        cli.error(f'{type(exc).__name__}: {exc}')
