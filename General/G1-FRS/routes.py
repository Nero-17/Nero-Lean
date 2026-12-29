"""Generate independent route packets for one target in a trusted NeroLean graph.

Usage: python routes.py GRAPH.json [--target ID] [--out NEW_DIR]
Defaults to the first target. Share only fresh.txt with a new independent worker.
Review the public statement and allowed inputs for accidental hints first.

Optional target fields (graph defaults allowed except for lean_type and public_statement):
public_statement (self-contained neutral restatement), allowed, acceptance,
public_inputs, imports (list of modules), baseline,
lemmas (qualified theorem names for library probes). Tags on reachable nodes
can be method ids. A target lean_type is a closed single-line Lean expression
without a declaration or proof, e.g. "∀ n : Nat, n + 0 = n".
Use a trusted source and review generated files. Compile probes separately
in the authorized Lean environment. They are unverified candidates.
"""

import argparse
from graphlib import TopologicalSorter
import json
from pathlib import Path
import re


# Key, features, alternative, falsification check. These rules select experiments.
RULES = (
    ("certificate", r"search|terminat|enumerat|decidab|certificate|搜索|终止|枚举|证书",
     "Enumerate a candidate with finite evidence and check identities instead of solving the full decision problem.",
     "Prove each check terminates, accepted data suffice, and every valid input admits discoverable evidence."),
    ("descent", r"recurs|descent|decreas|dimension drop|递归|下降|良基",
     "Factor the recursive calls through a well-founded relation. Try a lexicographic measure.",
     "Justify strict decrease on every edge and finite termination of equal-measure preparation."),
    ("shared", r"shared|common|joint witness|sampling|embedding|chosen|witness|共同|统一|逐处|采样|嵌入",
     "Choose one indexed witness before local checks, then derive all projections from that construction.",
     "Preserve the original quantifier order. Try mismatched choices and require a compatibility proof."),
    ("coordinates", r"joint[_ ](?:range|projection|span)|surject|tensor|clebsch|slot|multiplicity|联合投影|满射|张量|多端",
     "Write the joint map in native coordinates and find a simultaneous preimage or a full-rank minor.",
     "Test the diagonal map into two factors. Separate surjectivity cannot establish joint surjectivity."),
    ("elimination", r"polynomial|tensor|clebsch|slot|multiplicity|多项式|张量|重数|多端",
     "Separate multihomogeneous degrees, then eliminate unwanted components by coefficient identities.",
     "Check multiplicities, field characteristic and all index ranges. A two-factor test only screens the route."),
    ("analytic", r"interval|error bound|expansion|estimate|区间|估计|误差|展开",
     "Replace repeated estimates by a uniform analytic bound and specialize once.",
     "Check endpoint behavior, strictness, simultaneous constants and equality cases."),
    ("abstraction", r"abstract|naturality|invariant|uniform|抽象|自然性|不变量|一致",
     "Prove a uniform lemma over the weakest structure actually used and specialize to the original objects.",
     "Instantiate it on the real downstream call without stronger hypotheses or incompatible instances."),
    ("elementary", r"elementary|direct|finite (set|sum|cases)|case split|初等|有限集|分类",
     "Try a direct argument on generators or a finite case split using the exact input bounds.",
     "Prove coverage, including the empty case and all exceptional parameters."),
    ("library", r"library|mathlib|库内",
     "Search the pinned library by conclusion and instantiate an existing theorem before adding new lemmas.",
     "Match all hypotheses and definitions. Reject any unapproved external dependency."),
)


def strings(value, name):
    if not isinstance(value, list) or not all(isinstance(x, str) and x.strip() for x in value):
        raise ValueError(f"{name} must be a list of nonempty strings")
    return value


def probes(lean_type, imports, lemmas):
    if lean_type is None:
        return []
    if (not isinstance(lean_type, str) or not lean_type.strip()
            or re.search(r"[\r\n#]|:=|--|/-|\b(sorry|admit|axiom|unsafe|native_decide)\b", lean_type)):
        raise ValueError("expected a trusted single-line Lean type without a proof")
    for name in imports + strings(lemmas, "lemmas"):
        if not re.fullmatch(r"[^\W\d][\w']*(?:\.[^\W\d][\w']*)*", name):
            raise ValueError("expected simple qualified Lean names")
    tactics = ["rfl", "intros; assumption", "simp"]
    tactics += [f"exact {name}" for name in dict.fromkeys(lemmas)]
    if re.search(r"Nat|Int|ℕ|ℤ", lean_type):
        tactics.append("intros; omega")
    if "Mathlib" in imports:
        if re.search(r"[+*/^]|≤|≥|<|>", lean_type):
            tactics += ["intros; ring", "intros; linarith"]
        tactics += ["aesop", "exact?"]
    prefix = "".join(f"import {module}\n" for module in imports)
    prefix += f"\ntheorem neroRouteProbe : {lean_type} := by\n  "
    return [dict(name=f"Probe{i:02}", tactic=tactic,
                 source=prefix + tactic + "\n\n#print axioms neroRouteProbe\n")
            for i, tactic in enumerate(tactics, 1)]


def explore(graph, target=None):
    """Return task prompts and candidate sources. No solver is executed."""
    if not isinstance(graph, dict) or not isinstance(graph.get("nodes"), list):
        raise ValueError("expected a graph with a nodes list")
    nodes = {}
    for n in graph["nodes"]:
        if not isinstance(n, dict) or not isinstance(n.get("id"), str) or not n["id"].strip():
            raise ValueError("each node needs an id")
        if n["id"] in nodes:
            raise ValueError("duplicate node id")
        nodes[n["id"]] = n
    targets = strings(graph.get("targets", []), "targets")
    if target is None:
        if not targets:
            raise ValueError("specify a target")
        target = targets[0]
    if target not in nodes:
        raise ValueError("unknown target")
    deps = {k: strings(n.get("deps", []), "deps") for k, n in nodes.items()}
    order = list(TopologicalSorter(deps).static_order())
    needed = {target}
    for k in reversed(order):
        if k in needed:
            if k not in deps:
                raise ValueError(f"missing dependency {k}")
            needed.update(deps[k])
    goal = nodes[target]
    info = {**graph, **goal}
    public = {k: info[k] for k in ("allowed", "allowed_assumptions", "acceptance", "public_inputs", "imports") if k in info}
    public.update({k: goal[k] for k in ("statement", "lean_type") if k in goal})
    if "allowed_assumptions" in graph:
        public["allowed_assumptions"] = graph["allowed_assumptions"]
    if "public_statement" in goal:
        if not isinstance(goal["public_statement"], str) or not goal["public_statement"].strip():
            raise ValueError("empty public statement")
        public["statement"] = goal["public_statement"]
    if not any(isinstance(public.get(k), str) and public[k].strip() for k in ("statement", "lean_type")):
        raise ValueError("target needs a statement or lean_type")
    imports = strings(public.get("imports", ["Mathlib"]), "imports")
    candidates = probes(goal.get("lean_type"), imports, info.get("lemmas", []))
    fields = ("statement", "public_statement", "lean_type", "requires", "provides", "witnesses", "tags")
    tags = set(strings(graph.get("tags", []), "tags"))
    evidence = []
    for k in order:
        if k in needed:
            n = nodes[k]
            tags.update(strings(n.get("tags", []), "tags"))
            evidence.append((k, json.dumps([n.get(f) for f in fields], ensure_ascii=False)))
    methods = []
    for key, pattern, trial, guard in RULES:
        hits = [k for k, value in evidence if re.search(pattern, value, re.I)]
        if hits or key in tags or key in ("elementary", "library", "abstraction"):
            why = "explicit tag" if key in tags else ", ".join(hits[:4]) or "general alternative"
            methods.append(dict(id=key, why=why, trial=trial, guard=guard))
    methods.sort(key=lambda m: (m["why"] == "general alternative", m["id"] not in tags))
    task = ("Preserve the exact target, quantifiers, effective content and allowed dependencies. "
            "Supply a proof and one actual downstream application, or identify the first unresolved premise. "
            "Keep conditional work separate. Report retries, elapsed time and measured tokens when available.\n"
            + json.dumps(public, ensure_ascii=False, sort_keys=True))
    # Fresh workers get only the public contract, never route suggestions or graph metadata.
    fresh = "Design a proof independently. State the key obstacle and a test that could refute your approach.\n" + task
    direct = [{f: nodes[k][f] for f in ("id", "statement", "lean_type", "status", "witnesses", "requires", "assumptions", "provides") if f in nodes[k]}
              for k in deps[target]]
    if "scope" in graph:
        task += "\nScope: " + str(graph["scope"])
    context = task + "\nDirect inputs (verify availability): " + json.dumps(direct, ensure_ascii=False)
    if "public_statement" in goal and "statement" in goal:
        context += "\nOriginal label: " + str(goal["statement"])
    baseline = ("Follow the original proof and count unresolved premises.\n" + context
                + "\nOriginal route: " + str(info.get("baseline", "Use the supplied original proof.")))
    rewrite = ("Change the bottleneck while keeping the downstream interface. Test the first applicable alternative.\n"
               + context + "\n" + "\n".join(f"{m['id']}: {m['trial']} {m['guard']}" for m in methods))
    return dict(target=target, packets=dict(baseline=baseline, rewrite=rewrite, fresh=fresh),
                methods=methods, candidates=candidates)


def write(result, out):
    out.mkdir(parents=True, exist_ok=False)
    for name, text in result["packets"].items():
        (out / (name + ".txt")).write_text(text + "\n", encoding="utf-8")
    for item in result["candidates"]:
        (out / (item["name"] + ".lean")).write_text(item["source"], encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("graph", type=Path)
    parser.add_argument("--target")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        result = explore(json.loads(args.graph.read_text(encoding="utf-8-sig")), args.target)
        if args.out:
            write(result, args.out)
        print(json.dumps(result, indent=2))
    except (OSError, ValueError) as e:
        parser.error(str(e))
