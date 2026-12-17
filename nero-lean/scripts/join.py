"""Freeze and test one downstream Lean application in a trusted project.

    python join.py generate spec.json Probe.lean
    python join.py run spec.json Probe.lean PIN evidence.json
    python join.py audit spec.json Probe.lean PIN evidence.json

Example:
  {"imports":["Init"],"theorem":"Nat.add_zero","type":"∀ n : Nat, n + 0 = n",
   "downstream":{"type":"(1 : Nat) + 0 = 1","call":"$target 1"}}

Use one-line closed types and fully qualified names. Optional "universes" is
a list of universe names. "opens" and "scoped" are lists of namespaces to open.
Use downstream "parameters":"(n : Nat)" to bind arguments in its type and call.
For a separate consumer use downstream fields
"consumer":"Demo.applyTo", "call":"Demo.applyTo ($target 1)" and its result type.
The operator pins the reviewed spec and generated source before accepting a run.
Run only on the approved Lean host against an already built, frozen project.
Audit checks the recorded log, not its origin. Keep build fingerprints, source
coverage review and independent kernel replay as separate acceptance evidence.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import time


ALLOWED = {"propext", "Classical.choice", "Quot.sound"}
NAME = r"[A-Za-z][A-Za-z0-9_']*"
QUALIFIED = NAME + r"(?:\." + NAME + r")*"
BAD = re.compile(
    r"\b(sorry|admit|sorryAx|axiom|unsafe|native_decide|opaque|run_cmd|"
    r"elab|macro|by|let|set_option|partial|theorem|def|example)\b"
    r"|(?<!\w)_(?!\w)|--|/-|-/|[#`;\"\\\x00-\x1f]|\?_"
)


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def validate(s):
    keys = {"imports", "theorem", "type", "downstream"}
    options = {"universes", "opens", "scoped"}
    require(isinstance(s, dict) and keys <= s.keys() <= keys | options, "bad spec fields")
    d = s["downstream"]
    keys = {"call", "type"}
    require(isinstance(d, dict) and keys <= d.keys() <= keys | {"consumer", "parameters"},
            "bad downstream")
    imports = s["imports"]
    require(isinstance(imports, list) and imports, "imports required")
    names = [*imports, s["theorem"], d.get("consumer", s["theorem"])]
    for field in ("opens", "scoped"):
        require(isinstance(s.get(field, []), list), "expected namespace list")
        names.extend(s.get(field, []))
    for name in names:
        require(isinstance(name, str) and re.fullmatch(QUALIFIED, name), "bad qualified name")
    universes = s.get("universes", [])
    require(isinstance(universes, list) and all(
        isinstance(u, str) and re.fullmatch(NAME, u) for u in universes
    ), "bad universe list")
    for expr in [s["type"], d["type"], d["call"], d.get("parameters", "(unused)")]:
        require(isinstance(expr, str) and expr.strip() and not BAD.search(expr),
                "unsupported term, placeholder or command")
    if "parameters" in d:
        params = d["parameters"].strip()
        require(params[0] in "({[⦃" and params[-1] in ")}]⦄" and ":=" not in params
                and "$" not in params, "expected typed binders")
    head = d.get("consumer", "$target")
    call = d["call"].strip()
    require(call.count("$target") == 1 and re.fullmatch(re.escape(head) + r" +.+", call),
            "expected a direct application using $target once")
    require("$" not in call.replace("$target", "") and "$" not in s["type"] + d["type"],
            "unknown placeholder")


def render(s):
    validate(s)
    d = s["downstream"]
    name = s["theorem"]
    head = d.get("consumer", name)
    imports = "\n".join("import " + k for k in dict.fromkeys(["Lean"] + s["imports"]))
    levels = "universe " + " ".join(s["universes"]) if s.get("universes") else ""
    for key, cmd in (("opens", "open "), ("scoped", "open scoped ")):
        if s.get(key):
            levels += "\n" + cmd + " ".join(s[key])
    parameters = " " + d["parameters"] if "parameters" in d else ""
    body = "getLambdaBody" if parameters else "consumeMData"
    key = digest(canonical(s))
    ns = "NeroJoin" + key[:16]
    call = d["call"].replace("$target", name)
    arg_test = ""
    if "consumer" in d:
        arg_test = f"""
    unless body.getAppArgs.any (fun a => a.getAppFn'.isConstOf `{name}) do
      throwError "consumer argument does not invoke the target"
"""
    return f"""{imports}

set_option autoImplicit false
{levels}
namespace {ns}
theorem contract : ({s["type"]}) := @{name}
theorem downstream{parameters} : ({d["type"]}) := {call}
end {ns}

open Lean Meta Elab Command in
run_cmd do
  liftTermElabM do
    let actual ← getConstInfo `{name}
    let expected ← getConstInfo `{ns}.contract
    unless actual.levelParams.length == expected.levelParams.length do
      throwError "universe arity drift"
    let actualType := actual.type.instantiateLevelParams actual.levelParams
      (expected.levelParams.map Level.param)
    unless ← isDefEq actualType expected.type do
      throwError "target type drift"
    let .thmInfo joined ← getConstInfo `{ns}.downstream
      | throwError "missing downstream theorem"
    let body := joined.value.{body}
    unless body.isApp && body.getAppFn'.isConstOf `{head} do
      throwError "missing direct application"{arg_test}
    IO.println "NERO_JOIN_OK {key}"

#print axioms {name}
#print axioms {ns}.contract
#print axioms {ns}.downstream
"""


def inspect_log(s, code, log):
    require(type(code) is int and code == 0, "Lean process failed")
    require(isinstance(log, str) and not re.search(
        r"\b(?:sorry|admit|sorryAx|native_decide)\b|\berror:", log
    ), "placeholder or error in log")
    marker = "NERO_JOIN_OK " + digest(canonical(s))
    require(log.splitlines().count(marker) == 1, "missing or duplicate Lean join check")
    # Lean may wrap the three standard axiom names for long declarations.
    log = re.sub(r",\r?\n[ \t]+(?=[\w.]+[,\]])", ", ", log)
    names = re.findall(r"^#print axioms (.+)$", render(s), flags=re.M)
    reports = {}
    for name in names:
        prefix = "'" + name + "' "
        lines = [line for line in log.splitlines() if line.startswith(prefix)]
        require(len(lines) == 1, "missing or duplicate axiom check for " + name)
        detail = lines[0][len(prefix):]
        if detail == "does not depend on any axioms":
            reports[name] = []
        else:
            match = re.fullmatch(r"depends on axioms: \[([^\]]+)\]", detail)
            require(match, "unrecognized axiom report for " + name)
            deps = [item.strip() for item in match[1].split(",")]
            extra = set(deps) - ALLOWED
            require(not extra, "unexpected axioms: " + ", ".join(sorted(extra)))
            reports[name] = deps
    return reports


def pinned(s, check, pin):
    source = render(s).encode()
    require(digest(source) == pin and check.read_bytes() == source, "spec or source drift")


def audit(s, pin, record):
    require(isinstance(record, dict) and record.get("source_sha256") == pin
            and digest(render(s).encode()) == pin, "evidence pin mismatch")
    payload = {k: v for k, v in record.items() if k != "sha256"}
    require(digest(canonical(payload)) == record.get("sha256"), "evidence drift")
    require(record.get("spec_sha256") == digest(canonical(s)), "wrong spec")
    seconds = record.get("wall_seconds")
    require(type(seconds) in (float, int) and math.isfinite(seconds) and seconds >= 0,
            "invalid timing")
    return inspect_log(s, record.get("returncode"), record.get("log"))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="op", required=True)
    for op in ("generate", "run", "audit"):
        cmd = commands.add_parser(op)
        cmd.add_argument("spec", type=Path)
        cmd.add_argument("check", type=Path)
        if op != "generate":
            cmd.add_argument("pin")
            cmd.add_argument("evidence", type=Path)
    args = parser.parse_args()
    s = json.loads(args.spec.read_text(encoding="utf-8-sig"))
    require(args.check.suffix == ".lean", "expected a .lean probe")
    if args.op == "generate":
        source = render(s).encode()
        with args.check.open("xb") as f:
            f.write(source)
        print(digest(source))
        return
    pinned(s, args.check, args.pin)
    if args.op == "run":
        command = ["lake", "env", "lean", str(args.check.resolve())]
        require(not args.evidence.exists(), "use a fresh evidence path")
        start = time.monotonic()
        proc = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        record = dict(source_sha256=args.pin, spec_sha256=digest(canonical(s)),
                      command=command, wall_seconds=time.monotonic() - start,
                      returncode=proc.returncode, log=proc.stdout.decode("utf-8", "replace"))
        pinned(s, args.check, args.pin)
        record["sha256"] = digest(canonical(record))
        with args.evidence.open("xb") as f:
            f.write(canonical(record))
    record = json.loads(args.evidence.read_text(encoding="utf-8"))
    reports = audit(s, args.pin, record)
    print(json.dumps(dict(join_passed=True, axioms=reports, evidence_sha256=record["sha256"],
                          wall_seconds=record["wall_seconds"])))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as exc:
        raise SystemExit("join rejected: " + str(exc))
