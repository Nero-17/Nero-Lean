import sys
import tempfile
from pathlib import Path as P

sys.path.insert(0, str(P(__file__).resolve().parents[1] / "nero-lean" / "scripts"))
from lp4 import assemble, freeze, split

with tempfile.TemporaryDirectory() as t:
    d = P(t) / "test"
    s = "theorem L1 : True := by trivial\n" + "".join(
        f"theorem L{i} : True := by exact L{i-1}\n" for i in range(2, 101)
    )
    pin = freeze(s, d, {})
    spec, tasks, merged = assemble(d, pin)
    assert len(tasks) == 100 and spec["nodes"]["L100"]["needs"] == ["L99"]
    assert "L98" not in tasks["L100"]
    assert "variable (L99" in tasks["L100"]

    def reject(f):
        try:
            f()
        except ValueError:
            return
        raise AssertionError()

    reject(lambda: split(s.replace("trivial", "exact L99")))
    reject(lambda: split(s.replace("trivial", "sorry")))
    reject(lambda: assemble(d, "wrong"))
    (d / "L6.body").write_text(" by exact L5\n")
    assert assemble(d, pin)[2] == merged
    (d / "L6.body").write_text(" by trivial\n")
    assert [k for k, v in assemble(d, pin)[1].items() if tasks[k] != v] == ["L6"]
    (d / "L6.body").write_text(" by sorry\n")
    reject(lambda: assemble(d, pin))
    print(
        "100 tasks, isolation, cycle, drift, incremental and placeholder checks passed"
    )
