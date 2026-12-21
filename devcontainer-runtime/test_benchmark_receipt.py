import copy
import unittest
from benchmark_receipt import evaluate, VARIANTS, LIFECYCLES

def example():
    candidate = "ghcr.io/sempersupra/cedar-devcontainer-python@sha256:" + "a"*64
    trials = []
    for v in VARIANTS:
        for l in LIFECYCLES:
            for i in range(3):
                trials.append(dict(trial_id=f"{v}/{l}/{i}", variant=v, lifecycle=l,
                    machine="synthetic-machine", workspace_revision="b"*40, profile="python-only",
                    image_digest=candidate if v=="prebuilt-python" else None, status="pass",
                    readiness_seconds=10+i if v=="prebuilt-python" else 30+i,
                    phase_seconds={"build":None}))
    return dict(schema=1, provider="codespaces", synthetic=True, candidate=candidate, trials=trials)

class ReceiptTests(unittest.TestCase):
    def test_matched(self):
        r=evaluate(example())
        self.assertEqual(r["status"], "matched-evidence")
        self.assertEqual(r["comparisons"]["cold-create"]["median_seconds_saved"],20)
    def test_incomplete(self):
        d=example(); d["trials"].pop()
        self.assertEqual(evaluate(d)["comparisons"],{})
    def test_failure_retained(self):
        d=example(); d["trials"][0].update(status="fail",readiness_seconds=None)
        r=evaluate(d); self.assertEqual(r["comparisons"],{})
        self.assertEqual(r["cells"]["feature-python/cold-create"]["fails"],1)
    def test_duplicate(self):
        d=example(); d["trials"].append(copy.deepcopy(d["trials"][0]))
        with self.assertRaises(ValueError): evaluate(d)
    def test_mismatch(self):
        d=example(); d["trials"][0]["machine"]="different"
        with self.assertRaises(ValueError): evaluate(d)
    def test_mixed_profile(self):
        d=example(); d["trials"][0]["profile"]="other"
        with self.assertRaises(ValueError): evaluate(d)
    def test_wrong_digest(self):
        d=example(); d["trials"][-1]["image_digest"]=d["candidate"][:-1]+"c"
        with self.assertRaises(ValueError): evaluate(d)
    def test_nonfinite_or_boolean(self):
        for bad in (True, float("nan"), -1):
            d=example(); d["trials"][0]["readiness_seconds"]=bad
            with self.assertRaises(ValueError): evaluate(d)
    def test_non_synthetic(self):
        d=example(); d["synthetic"]=False
        with self.assertRaises(ValueError): evaluate(d)

if __name__=="__main__": unittest.main()
