import tempfile
from pathlib import Path
from unittest import TestCase
from harness.perspective import classify
from harness.publish import digest


class PerspectiveTest(TestCase):
    def test_independent_review_and_hold(self):
        quote = {"en": "Potential.", "context": "맥락"}
        for decision in ("approved", "hold"):
            calls = []

            def agent(role, payload, **kwargs):
                calls.append(role)
                if role == "perspective-classify":
                    return {"x": "?", "y": "1", "reason": "가능성을 말한다."}
                self.assertEqual(payload["draft"]["y"], "1")
                return {"decision": decision, "reason": "검토 결과"}

            with tempfile.TemporaryDirectory() as root:
                data, reason = classify(quote, Path(root), agent)
                self.assertEqual(calls, ["perspective-classify", "perspective-review"])
                if decision == "hold":
                    self.assertIsNone(data)
                    self.assertTrue(reason)
                else:
                    self.assertEqual(data["quoteDigest"], digest(quote))
                    binding = data.pop("binding")
                    self.assertEqual(binding, digest(data))
