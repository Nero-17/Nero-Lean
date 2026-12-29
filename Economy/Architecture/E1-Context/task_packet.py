"""Pure V15 packet builder. Route selection never authorizes verification or review."""
import hashlib
import json
import re
import unicodedata

ROUTES = ('direct', 'batch', 'recheck', 'conditional', 'strict', 'final')
_FIELDS = ('id', 'target', 'context', 'predecessors', 'hints', 'first_error')
_FORBIDDEN = re.compile(r"(?<![\w'])((?:sorry|sorryAx|admit|axiom|axioms|theorem|lemma|constant|constants|def|example|instance|class|structure|inductive|namespace|section|end|import|set_option|attribute|syntax|macro|run_tac|run_cmd|elab|unsafe|opaque|partial|initialize|builtin_initialize|implemented_by|native_decide|exact\?|apply\?|open|export|variable|variables|universe|universes|private|protected|abbrev|where|mutual|deriving|extern|notation|scoped|local|command|declaration_sorry))(?![\w'])")
_PRIVATE = re.compile(r'(?i)(?:-----BEGIN .*PRIVATE KEY|\b(?:password|api[_-]?key|authorization|bearer|access[_-]?token|lease[_-]?token)\s*[:= ]|https?://|[a-z]:[\\/]|/(?:home|mnt|tmp|root|var|Users)/)')


def _text(s):
    if not isinstance(s, str) or not s.strip() or _PRIVATE.search(s):
        raise ValueError('invalid or private packet field')
    if any(c != '\n' and unicodedata.category(c)[0] == 'C' for c in s):
        raise ValueError('invalid control character')
    return s


def _many(x):
    if isinstance(x, str):
        x = [x] if x else []
    if not isinstance(x, list):
        raise ValueError('expected list of strings')
    return list(dict.fromkeys(_text(s) for s in x))


def _hash(s):
    return hashlib.sha256(s.encode('utf-8')).hexdigest()


def _route(task):
    requested = task.get('route', 'auto')
    if requested not in ('auto',) + ROUTES:
        raise ValueError('unsupported route')
    if requested == 'final' or task.get('final') or task.get('kind') == 'final':
        return 'final'
    if requested == 'strict' or any(task.get(k) for k in
          ('assembly','shared_witness','common_witness','complex','condition_index','strict')):
        return 'strict'
    if requested == 'conditional' or any(task.get(k) for k in
          ('conditional','conditions','pending','required_premises')):
        return 'conditional'
    if requested == 'recheck' or task.get('existing_source') or task.get('has_draft'):
        return 'recheck'
    if task.get('deps') or task.get('predecessors'):
        return 'conditional'
    if requested == 'batch' or (requested == 'auto' and task.get('template')):
        return 'batch'
    return 'direct'


def _size(packet):
    return len(json.dumps(packet, ensure_ascii=False, sort_keys=True,
                          separators=(',', ':')).encode('utf8'))


_LOCAL_DECL = re.compile(r"(?<![\w'.])(?:def|abbrev|structure|inductive|class|instance|opaque)\b")
_PROOF_CONTENT = re.compile(r"(?<![\w'.])(?:theorem|lemma|example|sorry|sorryAx|admit|axiom|by|proof|run_cmd|run_tac|elab|macro|syntax|import)\b")


def context_digest(lines):
    """SHA256 of the ordered, deduplicated final UTF-8 JSON string array."""
    return _hash(json.dumps(_many(lines), ensure_ascii=False, separators=(',', ':')))


def _context(task):
    # Only the independently approved list may supply missing text. The prefix
    # is a presence check, never a source of definitions, proofs or suggestions.
    context = _many(task.get('context', []))
    strict = task.get('require_context', False)
    if type(strict) is not bool:
        raise ValueError('invalid_context_policy')
    required = task.get('required_context', [])
    if not isinstance(required, list):
        raise ValueError('invalid_required_context')
    required = _many(required)
    if strict:
        prefix = task.get('prefix')
        if not isinstance(prefix, str) or not prefix.strip():
            raise ValueError('missing_context_prefix')
        if task.get('prefix_sha256', _hash(prefix)) != _hash(prefix):
            raise ValueError('prefix_digest_mismatch')
        if _LOCAL_DECL.search(prefix) and not required:
            raise ValueError('missing_required_context')
        if 'context_sha256' not in task:
            raise ValueError('missing_context_digest')
        digest = task['context_sha256']
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError('invalid_context_digest')
    for definition in required:
        if (not _LOCAL_DECL.search(definition) or _PROOF_CONTENT.search(definition)
                or any(marker in definition for marker in ('--','/-','-/','#','`','"'))):
            raise ValueError('unsafe_required_context')
    merged = list(dict.fromkeys(context + required))
    if 'context_sha256' in task and task['context_sha256'] != context_digest(merged):
        raise ValueError('context_digest_mismatch')
    return merged


def make(task: dict) -> dict:
    if not isinstance(task, dict):
        raise ValueError('expected task object')
    uid, target = _text(task.get('id')), _text(task.get('target'))
    route = _route(task)
    result = dict(id=uid, route=route, ready=False, reason='', packet={},
                  model_required=route in ('direct','batch','conditional'),
                  target_sha256=_hash(target))
    def stop(reason):
        result['reason'] = reason
        return result
    if task.get('target_sha256', _hash(target)) != _hash(target):
        return stop('target_digest_mismatch')
    context = None
    if any(k in task for k in ('require_context','required_context','context_sha256')):
        try:
            context = _context(task)
        except ValueError as exc:
            return stop(str(exc))
        result['context_sha256'] = context_digest(context)
    if route == 'recheck' and not (task.get('existing_source') or task.get('has_draft')):
        return stop('missing_existing_source')
    if route == 'batch' and not task.get('template'):
        return stop('missing_template')
    if route == 'batch':
        result['template'] = _text(task['template'])
    if not result['model_required']:
        result['ready'] = True
        return result
    budget = task.get('max_bytes', task.get('budget_bytes', 8192))
    if type(budget) is not int or not 1 <= budget <= 1048576:
        raise ValueError('invalid byte budget')
    packet = {'id':uid, 'target':target}
    for k, values in [('context',context if context is not None else _many(task.get('context',[]))),
                      ('predecessors',_many(task.get('predecessors',[])) + _many(task.get('deps',[]))),
                      ('hints',_many(task.get('hints',[])))]:
        if values:
            packet[k] = list(dict.fromkeys(values))
    error = task.get('first_error') or task.get('error')
    if error:
        if not isinstance(error, str):
            raise ValueError('invalid error')
        lines = [line.strip() for line in error.splitlines() if line.strip()]
        first = next((line for line in lines if 'error:' in line.lower()), next(iter(lines), ''))
        first = re.split(r'(?i)error:\s*', first, maxsplit=1)[-1][:320]
        if first and not _PRIVATE.search(first):
            packet['first_error'] = _text(first)
        else:
            result['error_omitted'] = True
    if _size(packet) > budget and packet.pop('first_error',None):
        result['error_omitted'] = True
    result['bytes'] = _size(packet)
    if result['bytes'] > budget:
        return stop('packet_over_budget')
    assert set(packet).issubset(_FIELDS)
    result.update(ready=True,packet=packet)
    return result


def wrap(task: dict, body: str) -> str:
    """Use only caller-approved frozen fragments. This is not a Lean parser."""
    if not isinstance(task,dict):
        raise ValueError('expected task object')
    prefix, suffix = task.get('prefix'), task.get('suffix','')
    target = _text(task.get('target'))
    if not isinstance(prefix,str) or target not in prefix or not isinstance(suffix,str):
        raise ValueError('target missing from approved prefix')
    for k, val in [('prefix',prefix), ('suffix',suffix), ('target',target)]:
        if task.get(k+'_sha256', _hash(val)) != _hash(val):
            raise ValueError('frozen digest mismatch')
    if any(k in task for k in ('require_context','required_context','context_sha256')):
        if not make(task)['ready']:
            raise ValueError('context admission failed')
    body = _text(body)
    if len(body.encode()) > 65536 or _FORBIDDEN.search(body) or any(
            t in body for t in ('--','/-','-/','#','`','«','»','"','@[','$','\\')):
        raise ValueError('unsafe proof body')
    lines = body.split('\n')
    if any(line and not line.startswith(' ') for line in lines[1:]):
        raise ValueError('proof body escapes indentation')
    if prefix.endswith('\n') and lines[0] and not lines[0].startswith(' '):
        raise ValueError('expected indented proof')
    stack=[]
    for c in body:
        if c in '([{⟨':
            stack.append(c)
        if c in ')]}⟩' and (not stack or stack.pop() != '([{⟨'[')]}⟩'.index(c)]):
            raise ValueError('unbalanced proof body')
    if stack:
        raise ValueError('unbalanced proof body')
    return prefix+body+suffix
