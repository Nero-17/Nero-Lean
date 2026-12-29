"""Reviewed Mathlib source headers only. Never accepts paths from packets."""
import re, subprocess, time
from pathlib import Path
import os
_ROOT=Path(os.environ.get("NERO_MATHLIB",".lake/packages/mathlib"))
_REV='fc4f59e577feb1a4956671bc04ac18aaaf8cd842'
_TABLE=(
 ('choose','Data/Nat/Choose/Basic','Nat','choose_succ_succ choose_eq_zero_iff choose_ne_zero_iff choose_two_right choose_symm choose_succ_left choose_self'),
 ('choose','Data/Nat/Choose/Bounds','Nat','choose_le_two_pow choose_lt_two_pow choose_le_pow'),
 ('orderOf IsOfFinOrder','GroupTheory/OrderOfElement','','orderOf_dvd_iff_pow_eq_one pow_orderOf_eq_one isOfFinOrder_iff_pow_eq_one orderOf_pos_iff orderOf_eq_one_iff'),
 ('index relIndex','GroupTheory/Index','Subgroup','relIndex_mul_index index_dvd_of_le relIndex_dvd_index_of_le index_top index_bot'),
 ('log','Analysis/SpecialFunctions/Log/Basic','Real','exp_log log_exp log_mul log_pow log_div log_pos log_nonneg log_le_log'),
 ('natDegree coeff','Algebra/Polynomial/Degree/Operations','Polynomial','coeff_eq_zero_of_natDegree_lt le_natDegree_of_ne_zero natDegree_add_le natDegree_mul_le'),
 ('card','Data/Finset/Card','Finset','card_le_card card_ne_zero card_insert_of_notMem card_insert_le card_singleton card_empty card_ne_zero_of_mem'),
 ('Prime','Data/Nat/Prime/Basic','Nat','Prime.dvd_iff_eq Prime.eq_two_or_odd prime_mul_iff not_prime_of_dvd_of_lt'),
)
def _git(end,*args):
    left=end-time.monotonic()
    if left<=0: raise TimeoutError
    return subprocess.run(['/usr/bin/git','--no-replace-objects','-C',str(_ROOT),*args],
        env={'PATH':'/usr/bin:/bin','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null',
             'GIT_ALLOW_PROTOCOL':'','GIT_TERMINAL_PROMPT':'0','GIT_NO_LAZY_FETCH':'1'},
        timeout=left,check=True,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL).stdout

def _words(s):
    return set(re.findall(r'[a-zA-Z]\w*|[≤≥≠∣↔⊆∈^*+/<>]|[012]\b',s))

def _headers(src,ns,names):
    for line in src.splitlines():
        m=re.fullmatch(r'(?:theorem|lemma) ([\w.]+) (.{1,210}?) :=.*',line)
        if m and m[1] in names and ':' in m[2] and not re.search(
                r'--|/-|[";]|\b(?:by|let|where|sorry|admit|proof|do)\b',m[2]):
            yield (ns+'.' if ns else '')+m[1]+' '+m[2]

def hints(tasks):
    try:
        end=time.monotonic()+0.35
        if not isinstance(tasks,list) or not 1<=len(tasks)<=64: return []
        chunks=[]
        for row in tasks:
            target=row['target']
            if not isinstance(target,str) or not target: return []
            chunks.append(target[:2048])
            ctx=row.get('context',[])
            if isinstance(ctx,list):
                chunks.extend(x[:512] for x in ctx[:4] if isinstance(x,str))
        words=_words(' '.join(chunks)[:32768])
        sources=[t for t in _TABLE if words.intersection(t[0].split())
                 and (t[2] not in ('Finset','Real','Subgroup') or t[2] in words)
                 and (t[0]!='Prime' or 'Nat' in words)]
        if not sources or _ROOT.resolve()!=_ROOT or _git(end,'rev-parse','HEAD').strip()!=_REV.encode(): return []
        picks=[]
        for keys,path,ns,names in sources[:4]:
            blob=_REV+':Mathlib/'+path+'.lean'
            if not 0<int(_git(end,'cat-file','-s',blob))<=131072: continue
            src=_git(end,'cat-file','blob',blob).decode()
            headers=list(_headers(src,ns,names.split()))
            headers.sort(key=lambda h:-len(words & _words(h.split(' ',1)[1]) - set('nkmxypabsHtGKr')))
            picks.append(headers[:2])
        result=[]
        for rank in (0,1):
            for group in picks:
                if len(group)>rank and len(result)<4 and sum(len(x.encode()) for x in result+[group[rank]])<=720:
                    result.append(group[rank])
        if result and 'choose' in words:
            result.append('Nat.choose takes ℕ arguments. Cast the result before field division.')
        elif result and 'natDegree' in words:
            result.append('Polynomial.natDegree has type ℕ. Polynomial.degree takes values in WithBot ℕ.')
        elif result and 'orderOf' in words:
            result.append('orderOf is in the root namespace. Check finite order before using positivity.')
        return result
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,subprocess.SubprocessError):
        return []
