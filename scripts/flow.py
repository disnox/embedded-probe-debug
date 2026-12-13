"""Conservative lexical C data-flow hints. Never use inferred pointers as probe addresses."""
from collections import defaultdict
import re

if __package__:
    from . import project_inspect as project, acquisition as ac, trace_io as io
else:
    import project_inspect as project, acquisition as ac, trace_io as io


FIELD = r'[A-Za-z_]\w*(?:\.\w+|\[\d+\])*'
FUNCTION = re.compile(r'\b(\w+)\s*\(([^(){};]*)\)\s*\{')
CALL = re.compile(r'\b(\w+)\s*\(([^(){};]*)\)')


def functions(root, folders):
    index = defaultdict(list)
    visited = set()
    for directory in folders or ['.']:
        folder = (root/directory).resolve(strict=True)
        io.require(folder.is_relative_to(root) and folder.is_dir(),'invalid source directory')
        for path in project.inventory(folder):
            if path in visited or path.suffix.lower() not in project.SOURCE:
                continue
            visited.add(path)
            try:
                text = project.text(path)
            except (OSError, ValueError):
                continue
            text = re.sub(r'/\*.*?\*/|//[^\n]*|"(?:\\.|[^"\\])*"',
                          lambda m: re.sub('[^\n]',' ',m[0]),text,flags=re.S)
            pos = 0
            for match in FUNCTION.finditer(text):
                if match.start()<pos or match[1] in ('if','while','switch','for'):
                    continue
                depth = 1
                for brace in re.compile('[{}]').finditer(text,match.end()):
                    depth += 1 if brace[0]=='{' else -1
                    if not depth:
                        pos = brace.end()
                        args = [re.findall(r'\w+',v) for v in match[2].split(',') if v.strip() not in ('','void')]
                        index[match[1]].append((path.relative_to(root).as_posix(),text.count('\n',0,match.end())+1,
                                                [a[-1] if a else '' for a in args],text[match.end():pos-1]))
                        break
    return index


def trace(root, settings, names):
    index = functions(root,settings.get('source_dirs'))
    roots = {k.split('.')[0] for k in names}
    edges, calls, seen = [], [], set()
    ambiguous = set()

    def walk(fn, env, chain):
        key = (fn,tuple(sorted(env.items())))
        if key in seen or len(seen)>=2048 or len(chain)>=6 or fn in chain:
            return
        if len(index[fn])!=1:
            ambiguous.add(fn)
            return
        seen.add(key)
        file, line, _, body = index[fn][0]
        aliases = dict(env)
        for statement in re.finditer(r'[^;{}]+;',body):
            code = re.sub(r'\s*(?:->|\.)\s*','.',statement[0].strip())
            location = dict(file=file,line=line+body.count('\n',0,statement.start())+
                            len(re.findall('\n',statement[0][:len(statement[0])-len(statement[0].lstrip())])),
                            function=fn,callers=list(chain))
            def field(token):
                base,sep,tail = token.partition('.')
                return aliases.get(base,base)+sep+tail
            for call in CALL.finditer(code):
                callee = call[1]
                if callee not in index or callee==fn:
                    continue
                if len(index[callee])!=1:
                    ambiguous.add(callee)
                    continue
                args = [a.strip().lstrip('&').strip() for a in call[2].split(',')]
                params = index[callee][0][2]
                bound = {k:field(a) for k,a in zip(params,args) if re.fullmatch(FIELD,a) and
                         field(a).split('.')[0] in roots}
                if bound:
                    calls.append(dict(location,callee=callee,bindings=bound))
                    walk(callee,bound,chain+(fn,))
            m = re.search('('+FIELD+r')\s*([+*/-]?=)(?!=)(.*);',code,re.S)
            if not m:
                continue
            dest, expression = field(m[1]), m[3].strip()
            if dest in names:
                deps = sorted({field(x) for x in re.findall(FIELD,expression) if field(x) in names})
                if m[2]!='=' and dest not in deps:
                    deps.append(dest)
                edges.append(dict(location,write=dest,reads=deps,confidence='call-site' if chain else 'lexical'))
            elif '.' not in m[1] and m[2]=='=':
                token = expression.lstrip('&').strip()
                if re.fullmatch(FIELD,token) and field(token).split('.')[0] in roots:
                    aliases[m[1]]=field(token)
                else:
                    aliases.pop(m[1],None)

    for fn, entries in index.items():
        if any(any(k in body for k in roots) for _,_,_,body in entries):
            walk(fn,{},())
    return dict(writes=edges[:500],calls=calls[:500],ambiguous_functions=sorted(ambiguous),
                truncated=len(seen)>=2048 or max(len(calls),len(edges))>500,
                scope='Simple C members and call arguments, depth 6. Check macros, shadowing and dynamic dispatch.')


def rounds(report, settings, required):
    limit = ac.integer(settings.get('channel_limit',8),1,12)
    selected = report['roles']
    order = list(dict.fromkeys([*required,'sequence','actuator','limit','raw','filtered','fault',*selected]))
    names = list(dict.fromkeys(selected[k]['choice'] for k in order if k in selected and selected[k]['choice']))
    core = list(dict.fromkeys(selected[k]['choice'] for k in required if k in selected and selected[k]['choice']))
    graph = report['flow']['writes']
    related = [src for row in graph if row['write'] in core for src in row['reads']]
    rest = list(dict.fromkeys(k for k in related+names if k not in core))
    blocked = list(report['missing'])+list(report['unresolved'])
    if len(core)>limit or (rest and len(core)==limit):
        blocked.append('insufficient channels for common references')
    roots = {k.split('.')[0] for k in core+rest if '.' in k}
    if len(roots)>1 and settings.get('confirmed_instances')!=sorted(roots):
        blocked.append('confirm instance roots '+str(sorted(roots)))
    batches = []
    if not blocked and core:
        step = max(1,limit-len(core))
        for i in range(0,max(1,len(rest)),step):
            group = core+rest[i:i+step]
            result = dict(signals=group,anchors=core,review_units=[n for n in group if n not in report['metadata']
                                                                  or n in report.get('needs_review',[])])
            if settings.get('budget'):
                result['budget'] = ac.budget(dict(settings['budget'],channels=len(group)))
            batches.append(result)
    return dict(blocked=blocked,rounds=batches)
