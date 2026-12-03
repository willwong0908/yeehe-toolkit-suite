from __future__ import annotations

import unittest

from scripts import evaluate_review_context as pilot


class QualityPilotTests(unittest.TestCase):
    def test_labels_and_human_reasons_are_withheld_from_both_model_arms(self):
        case = {"id": "a", "source": "Source", "target": "Target", "info": [],
                "human_reason": "A human rejected the issue", "expected_has_issue": False,
                "kind": "fixture", "nearby_context": [{"source": "Other", "target": "Another"}]}
        self.assertEqual(pilot.model_item(case, "baseline"), {"id": "a", "source": "Source", "target": "Target"})
        item = pilot.model_item(case, "neighbors")
        self.assertEqual(set(item), {"id", "source", "target", "nearby_context"})

    def test_feedback_is_not_treated_as_wholly_correct_gold(self):
        cases = [{"id": "a", "kind": "fixture", "expected_has_issue": True},
                 {"id": "b", "kind": "fixture", "expected_has_issue": False},
                 {"id": "c", "kind": "feedback_observation"}]
        result = pilot.summarize(cases, {"a": {"has_issue": True}, "b": {"has_issue": False}, "c": {"has_issue": True}}, [])
        self.assertEqual(result["scored_fixtures"], 2)
        self.assertEqual(result["false_positive_rate"], 0)
        self.assertEqual(result["miss_rate"], 0)
        self.assertEqual(result["feedback_flagged"], 1)

    def test_failed_cases_do_not_silently_count_as_clean_translations(self):
        result = pilot.summarize([{"id": "missing", "kind": "fixture", "expected_has_issue": True}], {}, [{"ok": False}])
        self.assertEqual(result["scored_fixtures"], 0)
        self.assertIsNone(result["miss_rate"])
        self.assertEqual(result["failed_requests"], 1)

    def test_fixtures_are_balanced_reproducible_and_have_bounded_neighbors(self):
        cases = pilot.synthetic_samples()
        self.assertEqual(cases, pilot.synthetic_samples())
        self.assertEqual(len(cases), 26)
        self.assertEqual(sum(case["expected_has_issue"] for case in cases), 13)
        self.assertTrue(all(len(case["nearby_context"]) <= 4 for case in cases))


if __name__ == "__main__":
    unittest.main()
