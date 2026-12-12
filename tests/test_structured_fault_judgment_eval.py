"""Stage 5A report and safety behavior without the Docker lab."""

import importlib.util
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest


SPEC = importlib.util.spec_from_file_location(
    "structured_fault_judgment_eval",
    Path(__file__).resolve().parents[1] / "scripts/structured-fault-judgment-eval.py",
)
runner = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = runner
SPEC.loader.exec_module(runner)


def round_record(index, status="DECIDED", result=0):
    return {
        "roundNo": index,
        "status": status,
        "result": result,
        "sceneId": "cause-judge",
    }


class EvaluationTests(unittest.TestCase):
    def test_reference_denominator_counts_unique_cases_sent_per_round(self):
        outcome = runner.make_lane_result()
        outcome.update(
            processStatus="SUCCESS",
            rounds=[
                dict(
                    round_record(1), includedCaseIds=["case1", "case1", "case2"],
                    usedCaseIds=["case1", "case1", "outside"],
                ),
                dict(round_record(2), includedCaseIds=["case1"], usedCaseIds=["case1"]),
            ],
        )
        results = runner.tally([{"baseline": outcome}], "baseline")
        self.assertEqual(results["referenceDenominator"], 3)
        self.assertEqual(results["referenceUsed"], 2)

    def test_no_cases_or_missing_ticket_have_explicit_denominators(self):
        results = runner.tally([{"baseline": runner.make_lane_result()}], "baseline")
        self.assertEqual(results["referenceDenominator"], 0)
        self.assertEqual(results["referenceUsed"], 0)
        self.assertEqual(results["expectedTickets"], len(runner.FIXTURES))
        self.assertEqual(results["completedTickets"], 0)
        self.assertEqual(results["fixtureMatchTickets"], 0)

    def test_duplicate_and_missing_rounds_are_rejected(self):
        zero = next(item for item in runner.FIXTURES if item.key == "ZERO")
        for rounds in ([round_record(1), round_record(1), round_record(3)], [round_record(1), round_record(3)]):
            with self.subTest(rounds=rounds):
                outcome = runner.make_lane_result()
                outcome.update(processStatus="SUCCESS", rounds=rounds, hasReport=True)
                runner.validate_result(zero, "baseline", outcome)
                self.assertIn("轮次缺失、重复或无序", outcome["issues"])

    def test_failed_round_cannot_be_a_legal_zero_or_have_a_new_report(self):
        invalid = next(item for item in runner.FIXTURES if item.key == "BAD")
        outcome = runner.make_lane_result()
        outcome.update(
            processStatus="FAILED",
            rounds=[dict(round_record(1, "UNDETERMINED"), errorCode="INVALID")],
            hasReport=True,
        )
        runner.validate_result(invalid, "baseline", outcome)
        self.assertIn("未执行或失败的轮次出现了判断值", outcome["issues"])
        self.assertIn("技术失败后出现本次报告", outcome["issues"])

    def test_candidate_counts_review_calls_only_after_candidate_start(self):
        marker = "QA-EVAL-BAD-UNIT"
        with TemporaryDirectory() as directory:
            log = Path(directory) / "model.log"
            log.write_text(f'{{"model":"qa-review","case":"{marker}","invalid":true}}\n')
            offset = log.stat().st_size
            with log.open("a") as stream:
                stream.write(f'{{"model":"qa-pilot","case":"{marker}","invalid":true}}\n')
                stream.write(f'{{"model":"qa-review","case":"{marker}","invalid":true}}\n')
            activity = runner.model_activity(log, offset, marker, "qa-pilot")
        self.assertEqual(activity["firstResponseValid"], False)
        self.assertEqual(activity["rootCauseCalls"], 2)
        self.assertEqual(activity["legacyReviewCalls"], 1)


if __name__ == "__main__":
    unittest.main()
