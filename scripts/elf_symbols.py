"""Locate ARM and RV32 executables and inspect writable objects offline."""

import argparse
from collections import Counter
from datetime import datetime, timezone
from io import BytesIO
from hashlib import sha256
import os
import re
from pathlib import Path

if __package__:
    from . import watch, trace_io as io
else:
    import watch
    import trace_io as io


MAX_SIZE = 64 * 1024**2
MACHINES = {40: 'EM_ARM', 243: 'EM_RISCV'}
QUALIFIERS = {'DW_TAG_volatile_type', 'DW_TAG_const_type', 'DW_TAG_typedef', 'DW_TAG_restrict_type'}


def scan(root):
    root = root.resolve(strict=True)
    io.require(root.is_dir(), 'expected a project directory')
    files = []
    for folder, dirs, names in os.walk(root):
        base = Path(folder)
        dirs[:] = [s for s in dirs if s not in {'.git', '.venv', 'node_modules'}
                   and (base/s).resolve() == base/s]
        for name in names:
            path = base / name
            if path.suffix.lower() not in {'.elf', '.axf', '.out'} or path.is_symlink() or not path.is_file():
                continue
            with path.open('rb') as stream:
                head = stream.read(20)
            machine = MACHINES.get(int.from_bytes(head[18:20], 'little'))
            if len(head) < 20 or head[:6] != b'\x7fELF\x01\x01' or head[16:18] != b'\x02\x00' or not machine:
                continue
            stamp = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec='microseconds')
            files.append({'path': path.relative_to(root).as_posix(), 'modified_utc': stamp, 'machine': machine})
    return sorted(files, key=lambda v: v['modified_utc'], reverse=True)


def type_die(die):
    for _ in range(24):
        if 'DW_AT_type' not in die.attributes:
            return None
        die = die.get_DIE_from_attribute('DW_AT_type')
        if die.tag not in QUALIFIERS:
            return die


def layout(owner, size, path='', offset=0, depth=0):
    """Yield fixed, naturally aligned words. Reject unknown offsets and indirect storage."""
    if owner is None or depth > 8:
        return
    width = owner.attributes.get('DW_AT_byte_size')
    if not width or width.value != size:
        return
    if owner.tag == 'DW_TAG_base_type':
        enc = owner.attributes.get('DW_AT_encoding')
        kind = enc and {4:'f32', 5:'i32', 7:'u32'}.get(enc.value)
        if size == 4 and kind and offset % 4 == 0:
            yield path, offset, kind
        return
    if owner.tag != 'DW_TAG_structure_type':
        return
    constants = {'DW_FORM_data1','DW_FORM_data2','DW_FORM_data4','DW_FORM_data8',
                 'DW_FORM_udata','DW_FORM_sdata','DW_FORM_implicit_const'}
    for member in owner.iter_children():
        if member.tag != 'DW_TAG_member':
            continue
        attrs = member.attributes
        name, loc = attrs.get('DW_AT_name'), attrs.get('DW_AT_data_member_location')
        if not name or not loc or 'DW_AT_bit_size' in attrs or loc.form not in constants:
            continue
        field = name.value.decode('utf-8','replace')
        child = type_die(member)
        length = child and child.attributes.get('DW_AT_byte_size')
        if (not length or not re.fullmatch(r'[a-zA-Z_]\w*', field) or
                not 0 <= loc.value < loc.value + length.value <= size):
            continue
        yield from layout(child, length.value, path+'.'+field, offset+loc.value, depth+1)


def hints(image, roots=None):
    if not image.has_dwarf_info(strict=True):
        return {}
    result = {}
    for cu in image.get_dwarf_info(follow_links=False).iter_CUs():
        name = cu.get_top_DIE().attributes.get('DW_AT_name')
        source = name.value.decode('utf-8', 'replace').replace('\\','/').split('/')[-1] if name else ''
        for die in cu.iter_DIEs():
            if die.tag != 'DW_TAG_variable':
                continue
            attrs = die.attributes
            loc = attrs.get('DW_AT_location')
            # Exactly one little-endian DW_OP_addr. Never evaluate dynamic expressions.
            if not loc or loc.form not in {'DW_FORM_exprloc','DW_FORM_block1','DW_FORM_block'}:
                continue
            expr = bytes(loc.value)
            if len(expr) != 5 or expr[0] != 3:
                continue
            # GCC may keep the external name and type on a header declaration, with
            # only DW_AT_location and DW_AT_specification on the actual definition.
            decl = die.get_DIE_from_attribute('DW_AT_specification') if 'DW_AT_specification' in attrs else die
            if decl.tag != 'DW_TAG_variable':
                continue
            key = (attrs.get('DW_AT_linkage_name') or decl.attributes.get('DW_AT_linkage_name')
                   or attrs.get('DW_AT_name') or decl.attributes.get('DW_AT_name'))
            if not key:
                continue
            identity = (int.from_bytes(expr[1:], 'little'), key.value.decode('utf-8','replace'))
            if roots is not None and identity[1] not in roots:
                continue
            if identity in result:
                result[identity] = (None, '', {})
                continue
            owner = type_die(die if 'DW_AT_type' in attrs else decl)
            width = owner and owner.attributes.get('DW_AT_byte_size')
            size = width.value if width else None
            words = {}
            offsets = set()
            for suffix, offset, kind in layout(owner, size):
                if suffix in words or offset in offsets:
                    words.clear()
                    break
                words[suffix] = (offset, kind)
                offsets.add(offset)
            result[identity] = (size, source, words)
    return result


def catalog(elf, bounds=None):
    from elftools.elf.elffile import ELFFile
    io.require(elf.stat().st_size <= MAX_SIZE, 'ELF exceeds 64 MiB')
    raw = elf.read_bytes()
    image = ELFFile(BytesIO(raw))
    machine = image['e_machine']
    io.require(image.elfclass == 32 and image.little_endian and machine in MACHINES.values()
               and image['e_type'] == 'ET_EXEC', 'expected linked little-endian ARM or RISC-V ELF32')
    tables = [s for s in image.iter_sections() if s.name == '.symtab']
    io.require(len(tables)==1 and tables[0]['sh_type']=='SHT_SYMTAB' and tables[0]['sh_entsize']==16
               and tables[0].num_symbols()<=350000, 'missing or invalid .symtab')
    # Offline RV32 inspection has no universal SRAM address range. Never infer a probe plan from this.
    if machine == 'EM_ARM':
        if bounds is None:
            bounds = ['0x20000000','0x40000000']
        lo,hi = watch.sram_window(bounds)
    elif bounds is not None:
        io.require(isinstance(bounds,(list,tuple)) and len(bounds)==2
                   and all(isinstance(x,str) for x in bounds), 'expected two address strings')
        lo,hi = (int(x,0) for x in bounds)
        io.require(0 <= lo < hi <= 2**32, 'expected ordered RV32 RAM bounds, end exclusive')
    else:
        lo,hi = 0, 2**32
    objects, names = [], Counter()
    sections = list(image.iter_sections())
    for symbol in tables[0].iter_symbols():
        names[symbol.name] += 1
        idx = symbol['st_shndx']
        if not isinstance(idx,int) or symbol['st_info']['type']!='STT_OBJECT':
            continue
        addr = symbol['st_value']
        objects.append((addr,addr+max(1,symbol['st_size']),idx,symbol.name))
    objects.sort()
    known = hints(image)
    candidates = []
    far = 0
    for index,(addr,end,idx,name) in enumerate(objects):
        overlaps = far>addr or index+1<len(objects) and objects[index+1][0]<end
        far = max(far,end)
        if overlaps or names[name]!=1 or not 0<idx<len(sections) or addr%4 or not lo<=addr<end<=hi:
            continue
        sec = sections[idx]
        if not (sec['sh_type'] in ('SHT_PROGBITS','SHT_NOBITS') and sec['sh_flags']&0x407==3
                and sec['sh_addr']<=addr<end<=sec['sh_addr']+sec['sh_size']<=2**32):
            continue
        if name in ('time_ms','time_us'):
            continue
        try:
            io.names_ok([name])
        except ValueError:
            continue
        size,source,words = known.get((addr,name),(4,'',{'':(0,'')}))
        if size != end-addr:
            continue
        for suffix, (offset,kind) in words.items():
            if suffix and names[name+suffix]:
                continue
            candidates.append(dict(name=name+suffix,addr=addr+offset,end=addr+offset+4,type=kind,origin=source))
    writable = [{'section':s.name,'start':hex(s['sh_addr']), 'end_exclusive':hex(s['sh_addr']+s['sh_size'])}
                for s in sections if s['sh_type'] in ('SHT_PROGBITS','SHT_NOBITS')
                and s['sh_flags']&0x407 == 3 and s['sh_size']]
    return dict(name=elf.name,hash=sha256(raw).hexdigest(),vars=candidates,sram=bounds,machine=machine,
                writable_sections=writable, dwarf=image.has_dwarf_info(strict=True))


def lookup(elf, query='', bounds=None):
    info = catalog(elf,bounds)
    key = query.casefold()
    return {'elf':info['name'], 'elf_sha256':info['hash'], 'sram':info['sram'],'machine':info['machine'],
            'writable_sections':info['writable_sections'], 'dwarf':info['dwarf'],
            'symbols':[{'name':v['name'], 'address':f"0x{v['addr']:08x}",
                        'type':v['type'] or None, 'source':v['origin'] or None}
                       for v in info['vars'] if key in v['name'].casefold() or key in v['origin'].casefold()]}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cmd = cli.add_subparsers(dest='cmd',required=True)
    cmd.add_parser('scan').add_argument('root',type=Path)
    symbols = cmd.add_parser('list')
    symbols.add_argument('elf',type=Path)
    symbols.add_argument('--sram',nargs=2,metavar=('START','END'))
    symbols.add_argument('--query',default='',help='part of the symbol or compilation unit name')
    args = cli.parse_args()
    try:
        if args.cmd=='scan':
            result = scan(args.root)
        else:
            result = lookup(args.elf,args.query,args.sram)
        print(io.encode(result,2))
    except Exception as exc:
        cli.error(f'{type(exc).__name__}: {exc}')


if __name__=='__main__':
    main()
