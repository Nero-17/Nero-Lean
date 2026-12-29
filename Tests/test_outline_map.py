import json
import unittest
from outline_map import compile_map


def work(key):
    return dict(id=key, task="prove " + key, target=key, hints="induction",
                inputs="n", output="work/" + key + ".lean", acceptance="kernel",
                deps=[], seconds=15)


def paper(s, u, r, w):
    return dict(project="P", owner="O", version="V", host="H", verifier="W",
                sections=[dict(id=f"s{i}", subsections=[
                    dict(id=f"u{j}", results=[
                        dict(id=f"r{k}", source=f"p.{i+1}", work=[
                            work(f"t{i}_{j}_{k}_{n}") for n in range(w)])
                        for k in range(r)]) for j in range(u)]) for i in range(s)])


class MapTests(unittest.TestCase):
    def test_large(self):
        result = compile_map(paper(8, 3, 10, 2))
        self.assertEqual(result["counts"], dict(sections=8, subsections=24,
                         results=240, workers=480, managers=273, total=753))
        self.assertEqual(result, json.loads(json.dumps(result)))
        self.assertEqual(len(result["groups"]), 240)

    def test_irregular(self):
        m = paper(2, 2, 2, 1)
        m["sections"][1]["subsections"].pop()
        results = m["sections"][1]["subsections"][0]["results"]
        results.pop()
        rows = results[0]["work"]
        rows.append(dict(work("join"), kind="join", priority=7,
                         deps=[rows[0]["id"], "t0_0_0_0"]))
        before = json.dumps(m)
        result = compile_map(m)
        self.assertEqual(json.dumps(m), before)
        self.assertEqual(result["counts"]["workers"], 6)
        path = "/root/s1/u0/r0"
        self.assertEqual(result["groups"][path], dict(section="s1", subsection="u0",
                         lead="/root/s1", sublead="/root/s1/u0", author=path))
        self.assertEqual(result["managers"][path], "/root/s1/u0")
        self.assertIsNone(result["managers"]["/root"])
        self.assertEqual(result["tasks"][-1], dict(rows[-1], group=path, source="p.2"))
        self.assertEqual(result["tasks"][0]["priority"], 0)

    def test_invalid(self):
        for key, value in [("seconds", True), ("seconds", 0), ("priority", 1.2),
                           ("deps", ["absent"]), ("deps", ["t0_0_0_0"]),
                           ("deps", ["t1_0_0_0"] * 2), ("id", "t1_0_0_0"),
                           ("output", "work/T1_0_0_0.lean"), ("output", "work/../x.lean"),
                           ("kind", "fake"), ("inputs", " ")]:
            m = paper(2, 1, 1, 1)
            m["sections"][0]["subsections"][0]["results"][0]["work"][0][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                compile_map(m)
        for patch in (dict(id="s1"), dict(id="../"), dict(subsections=[])):
            m = paper(2, 1, 1, 1)
            m["sections"][0].update(patch)
            with self.assertRaises(ValueError):
                compile_map(m)

    def test_cross_cycle(self):
        m = paper(2, 1, 1, 1)
        for i, section in enumerate(m["sections"]):
            section["subsections"][0]["results"][0]["work"][0]["deps"] = [f"t{1-i}_0_0_0"]
        with self.assertRaisesRegex(ValueError, "cycle"):
            compile_map(m)


if __name__ == "__main__":
    unittest.main()
