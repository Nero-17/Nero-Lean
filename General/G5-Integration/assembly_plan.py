"""Bounded candidate generation. Only a trusted verifier can discharge obligations."""
import re
import unicodedata

_ID = re.compile(r"[^\W\d][\w']*(?:\.[^\W\d][\w']*)*")
_BAD = set("""sorry sorryAx admit axiom axioms opaque unsafe partial extern
theorem lemma def example instance abbrev import open end section namespace
set_option syntax macro elab run_tac run_cmd by where deriving initialize
implemented_by native_decide exact? decide? noncomputable variable variables
constant constants universe universes inductive structure class mutual
attribute export include omit private protected scoped notation local
infix prefix postfix command builtin_initialize declaration_sorry""".split())


def _fragment(value, empty=False):
    if not isinstance(value, str) or len(value) > 16384 or (not empty and not value.strip()):
        raise ValueError('invalid declaration fragment')
    if any(unicodedata.category(c)[0] == 'C' for c in value):
        raise ValueError('control character')
    if any(t in value for t in ('--', '/-', '-/', ':=', ';', '#', '"', '`', '«', '»', '\\', '$', '?', '@[')):
        raise ValueError('unsafe syntax')
    if set(re.findall(r"[\w']+", value)) & _BAD:
        raise ValueError('forbidden token')
    stack = []
    for c in value:
        if c in '([{⟨':
            stack.append(c)
        if c in ')]}⟩' and (not stack or stack.pop() != '([{⟨'[')]}⟩'.index(c)]):
            raise ValueError('mismatched delimiter')
    if stack:
        raise ValueError('open delimiter')
    return value.strip()


def _ident(value):
    if not isinstance(value, str) or len(value) > 256 or not _ID.fullmatch(value) or '_' in value.split('.'):
        raise ValueError('expected declaration name')
    return _fragment(value)


def _names(values, numbers=False):
    if not isinstance(values, list) or len(values) > 64:
        raise ValueError('expected a bounded list')
    return [v if numbers and isinstance(v, str) and re.fullmatch('[0-9]{1,50}', v)
            else _ident(v) for v in values]


def prepare(spec: dict) -> dict:
    """args precede ordered premise replacements. Missing inputs fail closed."""
    if not isinstance(spec, dict):
        raise ValueError('expected spec')
    if 'condition_index' in spec:
        return backfill(spec, spec.get('events', []))
    chain = _names(spec.get('chain', []))
    imports = _names(spec.get('imports', []))
    name = _ident(spec.get('name'))
    statement = _fragment(spec.get('statement'))
    binders = _fragment(spec.get('binders', ''), True)
    if binders and (binders[0] not in '([{' or binders[-1] not in ')]}'):
        raise ValueError('expected explicit binder groups')
    lemmas = _names(spec.get('lemmas', [])) or chain
    args = _names(spec.get('args', []), True)
    limit = spec.get('limit', 12)
    if type(limit) is not int or not 1 <= limit <= 16:
        raise ValueError('limit outside 1..16')
    premises = spec.get('premises', {})
    if not isinstance(premises, dict) or len(premises) > 64:
        raise ValueError('expected premise map')
    required = _names(spec.get('required_premises', []))
    keys = list(dict.fromkeys(required + _names(list(premises))))
    resolved = {k: _ident(premises[k]) for k in keys if premises.get(k) not in (None, '')}
    pending = [k for k in keys if k not in resolved]
    if name in chain + lemmas + list(resolved.values()) or any(k in keys for k in resolved.values()):
        raise ValueError('self-reference or unresolved premise alias')
    for k in keys:
        if k in re.findall(r"[\w']+", binders) or k in args:
            raise ValueError('premise reintroduced as a parameter')
    result = dict(source='', candidates=[], pending=pending, resolved=resolved,
                  verified=False, name=name, imports=imports, lemmas=lemmas)
    if pending:
        return result
    if not lemmas:
        raise ValueError('no candidate lemmas')
    header = ''.join('import ' + i + '\n' for i in imports)
    header += '\nset_option autoImplicit false\n\ntheorem ' + name
    header += (' ' + binders if binders else '') + ' : ' + statement + ' := by\n'
    actual = list(resolved.values())
    calls = [' '.join([lemma] + args + actual) for lemma in lemmas]
    tactics = []
    if chain:
        term = ' '.join([chain[0]] + args + actual)
        for step in chain[1:]:
            term = step + ' (' + term + ')'
        tactics += ['exact ' + term, 'simpa using (' + term + ')']
    else:
        term = calls[0]
    tactics.append('exact ' + calls[0])
    if spec.get('casts', False):
        tactics.extend(['exact (' + term + ' : ' + statement + ')',
                        'simpa only [Nat.cast_ofNat] using (' + term + ')',
                        'exact_mod_cast (' + term + ')',
                        'convert (' + term + ') using 1 <;> simp'])
    if actual:
        tactics.append('exact ' + ' '.join([lemmas[0]] + args +
                       ['(' + k + ' := ' + v + ')' for k, v in resolved.items()]))
        tactics.append('apply ' + ' '.join([lemmas[0]] + args) +
                       ' <;> first | ' + ' | '.join('exact ' + v for v in actual))
    else:
        tactics.extend(['apply ' + calls[0], 'exact ' + lemmas[0]])
    tactics.append('simpa using (' + calls[0] + ')')
    if len(calls) > 1:
        tactics.extend(['exact ' + lemmas[0] + ' (' + calls[1] + ')',
                        'apply ' + lemmas[0] + ' <;> exact ' + calls[1]])
    tactics.extend('exact ' + c for c in calls[1:])
    tactics.extend('simpa using (' + c + ')' for c in calls[1:])
    tactics = list(dict.fromkeys(tactics))[:limit]
    result['candidates'] = [header + '  ' + t + '\n' for t in tactics]
    result['source'] = header + '  first\n' + ''.join('  | solve | ' + t + '\n' for t in tactics)
    return result


def _dependencies(row):
    deps = row.get('depends_on', [])
    if not isinstance(deps, list) or not all(isinstance(d, str) and d for d in deps):
        raise ValueError('invalid dependencies')
    return deps


def _cycle(graph, root, target):
    active, seen = set(), set()
    stack = [(root, False)]
    while stack:
        node, leaving = stack.pop()
        if leaving:
            active.remove(node)
            seen.add(node)
        elif node in active or node == target:
            return True
        elif node not in seen:
            active.add(node)
            stack.append((node, True))
            stack.extend((d, False) for d in graph.get(node, ()))
    return False


def backfill(spec: dict, events: list) -> dict:
    """Read only authenticated ledger snapshots, never untrusted submission events.
    SHA256 is compared with the frozen manifest. No Lean checking happens here.
    """
    if not isinstance(spec, dict) or not isinstance(events, list):
        raise ValueError('expected spec and event list')
    clean = dict(spec)
    index = clean.pop('condition_index', None)
    clean.pop('events', None)
    target = spec.get('id')
    if not isinstance(index, dict) or not isinstance(target, str) or not target:
        raise ValueError('expected frozen index and target id')
    keys = _names(list(index))
    supplied = spec.get('premises', {})
    if not isinstance(supplied, dict):
        raise ValueError('invalid premise map')
    required = list(dict.fromkeys(_names(spec.get('required_premises', [])) +
                                  keys + _names(list(supplied))))
    rows, graph = {}, {}
    for row in events:
        if not isinstance(row, dict) or not isinstance(row.get('id'), str) or not row['id']:
            raise ValueError('invalid ledger event')
        rows.setdefault(row['id'], []).append(row)
        graph.setdefault(row['id'], set()).update(_dependencies(row))
    issues, external, replacements = {}, [], {}
    fields = ('version', 'type', 'witness', 'declaration', 'sha256')
    for key in required:
        frozen = index.get(key)
        if not isinstance(frozen, dict):
            issues[key] = 'missing_index'
            continue
        declaration = _ident(frozen.get('declaration'))
        if supplied.get(key) not in (None, '', declaration):
            issues[key] = 'conflict'
            continue
        if declaration == spec.get('name') or declaration in required:
            issues[key] = 'cycle'
            continue
        if frozen.get('kind') == 'external':
            if (frozen.get('approved') is not True or
                not isinstance(frozen.get('citation'), str) or not frozen['citation'].strip()
                or not isinstance(frozen.get('type'), str) or not frozen['type'].strip()):
                issues[key] = 'unapproved_external'
                continue
            external.append(key)
        else:
            uid = frozen.get('id')
            if (frozen.get('kind', 'internal') != 'internal' or not isinstance(uid, str)
                or not uid or any(f not in frozen for f in fields)
                or not isinstance(frozen['type'], str) or not frozen['type'].strip()
                or not frozen['version'] or not isinstance(frozen['sha256'], str)
                or not re.fullmatch('[0-9a-f]{64}', frozen['sha256'])):
                issues[key] = 'invalid_index'
                continue
            candidates = rows.get(uid, [])
            if _cycle(graph, uid, target):
                issues[key] = 'cycle'
                continue
            if not candidates:
                issues[key] = 'pending'
                continue
            event = candidates[0]
            if any(any(e.get(f) != event.get(f) for f in fields + ('status', 'depends_on'))
                   for e in candidates[1:]):
                issues[key] = 'conflict'
                continue
            if event.get('status') != 'accepted':
                issues[key] = 'pending'
                continue
            mismatch = next((f for f in fields if f not in event or event[f] != frozen[f]), None)
            if mismatch:
                issues[key] = mismatch + '_mismatch'
                continue
            if 'depends_on' in frozen and _dependencies(frozen) != _dependencies(event):
                issues[key] = 'dependency_mismatch'
                continue
        replacements[key] = declaration
    clean.update(required_premises=required, premises=replacements)
    result = prepare(clean)
    result.update(issues=issues, external=external, ready=bool(result['source']) and not issues)
    return result
