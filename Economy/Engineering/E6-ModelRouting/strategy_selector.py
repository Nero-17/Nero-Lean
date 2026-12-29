"""Pure routing for approved V17 rows. Never run packet text or grant admission."""
import re

_NAME = r'[A-Za-z][A-Za-z0-9_]{0,47}'
_ATOM = rf'(?:{_NAME}|[0-9]{{1,4}})'
_PROP = rf'{_ATOM}(?: *= *{_ATOM})?'
_HEAD = re.compile(rf'(?:theorem|lemma) +{_NAME} *')
_BIND = re.compile(rf'\( *({_NAME}) *: *({_PROP}) *\) *')
_EQ = re.compile(rf'({_ATOM}) *= *({_ATOM})')
_RESERVED = re.compile(r'\b(?:by|do|where|let|in|match|with|sorry|admit|run_tac|run_cmd|macro|elab|syntax|unsafe|set_option)\b')


def _one(row):
    if row.get('first_error') or row.get('previous_sha') or row.get('retry_of'):
        return None, 'repair'
    s = row.get('target')
    ctx = row.get('context', [])
    if not isinstance(s, str) or not 1 <= len(s) <= 256:
        return None, 'target_size'
    if not isinstance(ctx, list) or len(ctx) > 8 or any(
            not isinstance(x, str) or len(x) > 96 for x in ctx):
        return None, 'context_size'
    facts = set()
    names = set()
    def add(m):
        if not m or m[1] in names or _RESERVED.search(m[0]):
            return False
        names.add(m[1])
        facts.add(m[2].replace(' ', ''))
        return True
    for x in ctx:
        if not add(re.fullmatch(rf' *({_NAME}) *: *({_PROP}) *', x)):
            return None, 'context_shape'
    s = s.strip(' \n').replace('\n', ' ')
    head = _HEAD.match(s)
    if head:
        s = s[head.end():]
        while s.startswith('('):
            m = _BIND.match(s)
            if len(names) >= 8 or not add(m):
                return None, 'binder_shape'
            s = s[m.end():]
        if not s.startswith(':'):
            return None, 'declaration_shape'
        s = re.sub(r' *:= *by$', '', s[1:].strip(' '))
    if _RESERVED.search(s) or not re.fullmatch(_PROP, s):
        return None, 'goal_shape'
    if s == 'True':
        return '  exact True.intro', 'true_intro'
    eq = _EQ.fullmatch(s)
    if eq and eq[1] == eq[2]:
        return '  rfl', 'atomic_reflexivity'
    if s.replace(' ', '') in facts:
        return '  assumption', 'literal_hypothesis'
    return None, 'no_exact_rule'


def plan(rows):
    if not isinstance(rows, list) or len(rows) > 64:
        raise ValueError('invalid batch')
    probe, model, reasons = {}, [], {}
    for row in rows:
        k = row.get('id') if isinstance(row, dict) else None
        if not isinstance(k, str) or not k.strip() or len(k) > 256 or k in reasons:
            raise ValueError('invalid or duplicate ID')
        body, reasons[k] = _one(row)
        if body is None:
            model.append(k)
        else:
            probe[k] = body
    return dict(probe=probe, model=model, reasons=reasons)
