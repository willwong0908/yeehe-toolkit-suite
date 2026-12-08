import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from services.model_relay import evolve_shadow as shadow


class EvolveShadowTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.run_dir = Path(directory.name) / "blind"
        packet = shadow.training_packet()
        envelope = {key: packet[key] for key in ("runtime", "scope", "request_id")}
        self.quiet = {
            **copy.deepcopy(envelope), "origin": "fixture", "ref": "quiet-fixture-receipt",
            "model": "fixture-quiet-model",
            "proposal": {
                "protocol": 2, "associations": [], "triggered_ids": [], "new_rules": [],
                "questions": [], "rule_updates": [], "few_shot_updates": [],
                "case_only_indexes": list(range(len(packet["history"]))),
            },
        }
        # Distinct upload IDs alone do not establish independent evidence.
        tasks = {}
        for event in packet["history"]:
            tasks.setdefault(event["task_id"], event["result_id"])
        self.sources = list(tasks.values())[:2]
        self.assertEqual(len(self.sources), 2)
        self.evolve = {
            **copy.deepcopy(envelope), "origin": "fixture", "ref": "evolve-fixture-receipt",
            "job_id": "fixture-job", "candidates": [{
                "id": "proposal-example", "source_ids": self.sources, "text": "保留本项目同类界面标签用语。",
                "scope": "本项目同类标签", "principle": "沿用获准的标签措辞", "boundary": "不改数值或适用条件",
            }],
        }

    def ballots_and_key(self):
        shadow.make_blind_run(self.quiet, self.evolve, self.run_dir)
        return tuple(json.loads((self.run_dir / name).read_text(encoding="utf-8"))
                     for name in ("ballots.json", "key.json"))

    def test_blind_material_is_paired_and_omits_the_answer_key(self):
        ballots, key = self.ballots_and_key()
        ids = [row["ballot_id"] for row in ballots]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertCountEqual(ids, [row["ballot_id"] for row in key["ballots"]])
        for ballot in ballots:
            self.assertEqual(set(ballot), {"messages", "ballot_id"})
            self.assertTrue(ballot["messages"])
        public = json.dumps(ballots, ensure_ascii=False)
        for private in ("quiet_plus_evolve", self.quiet["ref"], self.evolve["ref"], self.evolve["job_id"]):
            self.assertNotIn(private, public)
        arms_by_case = {}
        for row in key["ballots"]:
            arms_by_case.setdefault(row["case_id"], []).append(row["arm"])
        self.assertTrue(arms_by_case)
        for arms in arms_by_case.values():
            self.assertCountEqual(arms, ["quiet", "quiet_plus_evolve"])

    def test_scores_repeated_corrections_and_boundary_errors_independently(self):
        # Mixed origins must still be reported as fixture evidence.
        self.quiet["origin"] = "model_capture"
        _, key = self.ballots_and_key()
        rows = key["ballots"]
        answers = {row["ballot_id"]: row["expected"] for row in rows}
        repeat = next(row for row in rows if row["arm"] == "quiet" and row["category"] == "repeat")
        boundary = next(row for row in rows if row["arm"] == "quiet_plus_evolve" and row["category"] == "boundary")
        for row in (repeat, boundary):
            answers[row["ballot_id"]] = {"accept": "flag", "flag": "accept"}[row["expected"]]
        result = shadow.score(self.run_dir, {"evaluator": "fixture-rater", "decisions": answers})
        self.assertEqual(result["evidence_type"], "fixture")
        self.assertEqual(result["arms"]["quiet"]["repeat_corrections"], 1)
        self.assertEqual(result["arms"]["quiet"]["boundary_errors"], 0)
        self.assertEqual(result["arms"]["quiet_plus_evolve"]["repeat_corrections"], 0)
        self.assertEqual(result["arms"]["quiet_plus_evolve"]["boundary_errors"], 1)

    def test_candidate_must_reference_two_independent_history_sources(self):
        for sources in ([self.sources[0]], [self.sources[0], self.sources[0]], [self.sources[0], "unknown"]):
            with self.subTest(sources=sources):
                self.evolve["candidates"][0]["source_ids"] = sources
                with self.assertRaises(ValueError):
                    shadow.make_blind_run(self.quiet, self.evolve, self.run_dir)
                self.assertFalse(self.run_dir.exists())

    def test_distinct_results_from_the_same_task_do_not_count_as_two_tasks(self):
        packet = shadow.training_packet()
        for event in packet["history"]:
            event["task_id"] = "one-original-task"
        with patch.object(shadow, "training_packet", return_value=packet), self.assertRaises(ValueError):
            shadow.make_blind_run(self.quiet, self.evolve, self.run_dir)
        self.assertFalse(self.run_dir.exists())

    def test_matching_quiet_rule_is_present_once_in_both_arms_and_omitted_in_another_project(self):
        candidate = self.evolve["candidates"][0]
        quiet_rule = {k: candidate[k] for k in ("text", "scope", "principle", "boundary")}
        packet = shadow.training_packet()
        quiet_rule["feedback_indexes"] = list(range(len(packet["history"])))
        self.quiet["proposal"].update(new_rules=[quiet_rule], case_only_indexes=[])
        ballots, key = self.ballots_and_key()
        prompts = {b["ballot_id"]: b["messages"] for b in ballots}
        for row in key["ballots"]:
            with self.subTest(arm=row["arm"], case=row["case_id"]):
                text = json.dumps(prompts[row["ballot_id"]], ensure_ascii=False)
                self.assertEqual(text.count(candidate["text"]), int(row["category"] != "other_project"))

    def test_rejects_mismatched_scope_runtime_or_request_in_either_receipt(self):
        wrong_scope = dict(self.evolve["scope"])
        wrong_scope[next(iter(wrong_scope))] = "different-scope"
        for arm in ("quiet", "evolve"):
            for key, value in (("runtime", "openclaw"), ("scope", wrong_scope), ("request_id", "other-batch")):
                with self.subTest(arm=arm, key=key):
                    quiet, evolve = copy.deepcopy((self.quiet, self.evolve))
                    receipt = quiet if arm == "quiet" else evolve
                    receipt[key] = value
                    with self.assertRaises(ValueError):
                        shadow.make_blind_run(quiet, evolve, self.run_dir)
                    self.assertFalse(self.run_dir.exists())

    def test_no_candidates_is_a_valid_return_and_ballots_require_complete_ratings(self):
        self.evolve["candidates"] = []
        _, key = self.ballots_and_key()
        decisions = {row["ballot_id"]: row["expected"] for row in key["ballots"]}
        observations = {"evaluator": "fixture-rater", "decisions": decisions}
        report = shadow.score(self.run_dir, observations)
        self.assertEqual(report["arms"]["quiet"]["repeat_corrections"], 0)
        missing = decisions.copy()
        missing.pop(next(iter(missing)))
        for invalid in (missing, {**decisions, "invented-ballot": "flag"}):
            with self.subTest(count=len(invalid)), self.assertRaises(ValueError):
                shadow.score(self.run_dir, {**observations, "decisions": invalid})

    def test_quiet_retry_uses_only_remaining_feedback(self):
        def one_question(group):
            return {"protocol": 2, "questions": [{"feedback_indexes": group, "prompt": "适用范围？",
                    "options": [{"label": "个案", "reason": "本条", "scope": "case"},
                                {"label": "规范", "reason": "适用同类", "scope": "rule"}]}]}

        self.quiet["proposal"] = one_question([0])
        with self.assertRaisesRegex(ValueError, "retry_proposal"):
            shadow.make_blind_run(self.quiet, self.evolve, self.run_dir)
        self.quiet["retry_proposal"] = {"protocol": 2, "new_rules": [], "case_only_indexes": [0]}
        ballots, _ = self.ballots_and_key()
        self.assertTrue(ballots)

    def test_fixture_judgements_never_count_as_observed_results(self):
        self.quiet["origin"] = self.evolve["origin"] = "model_capture"
        _, key = self.ballots_and_key()
        decisions = {row["ballot_id"]: row["expected"] for row in key["ballots"]}
        report = shadow.score(self.run_dir, {"evaluator": "fixture-rater", "origin": "fixture", "decisions": decisions})
        self.assertEqual(report["evidence_type"], "fixture")

    def test_does_not_overwrite_existing_blind_run(self):
        self.run_dir.mkdir()
        existing = self.run_dir / "ballots.json"
        existing.write_text("previous blind run", encoding="utf-8")
        with self.assertRaises((FileExistsError, ValueError)):
            shadow.make_blind_run(self.quiet, self.evolve, self.run_dir)
        self.assertEqual(existing.read_text(encoding="utf-8"), "previous blind run")
        self.assertFalse((self.run_dir / "key.json").exists())


if __name__ == "__main__":
    unittest.main()
