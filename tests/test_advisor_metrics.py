"""Offline checks of the advisor's question-level denominators and date windows."""
import datetime
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "skills/muster"))
import stats_view


TODAY = datetime.datetime(2026, 11, 30, 12)


def sample(score=None, actual=None, *, check="retry", source="manual", outcome="scored", age=0):
    return {"check": check, "score": score, "actual": actual, "source": source if actual is not None else None,
            "outcome": outcome, "started": TODAY - datetime.timedelta(days=age)}


class AdvisorMetrics(unittest.TestCase):
    def test_distinct_denominators_and_inclusive_decision_boundaries(self):
        rows = [
            sample(0.7, True, source="auto"), sample(0.3, False), sample(0.9, False),
            sample(0.1, True), sample(0.2, False), sample(0.8), sample(0.31, True),
            sample(0.69, check="stall"), sample(outcome="skipped"), sample(outcome="invalid"),
            sample(outcome="discarded"),
        ]
        metrics = dict(stats_view.advisor_metrics(rows))
        self.assertEqual(metrics["Decision Advisor"], "11 evaluations")
        self.assertEqual(metrics["Valid scores"], "8")
        self.assertEqual(metrics["Decisive"], "6")
        self.assertEqual(metrics["Coverage"], "75.0%")
        self.assertEqual(metrics["Unavailable"], "3 (27.3%)")
        self.assertEqual(metrics["Skipped / invalid / discarded"], "1 / 1 / 1")
        self.assertEqual(metrics["Uncertain"], "2")
        self.assertEqual(metrics["Pending verification"], "1")
        self.assertEqual(metrics["Verified"], "5")
        self.assertEqual(metrics["Auto / manual"], "1 / 4")
        self.assertEqual(metrics["Correct / incorrect"], "3 / 2")
        self.assertEqual(metrics["Accuracy"], "60.0%")
        self.assertEqual(metrics["False positive rate"], "33.3%")
        self.assertEqual(metrics["False negative rate"], "50.0%")
        self.assertIn("60.0% accuracy (5 verified), 1 uncertain, 1 pending", metrics["Advisor: retry"])
        self.assertIn("- accuracy (0 verified), 1 uncertain, 0 pending", metrics["Advisor: stall"])

    def test_missing_evidence_is_not_negative(self):
        self.assertEqual(stats_view.advisor_metrics([]), [])
        missing = dict(stats_view.advisor_metrics([sample(outcome="invalid")]))
        for label in ("Accuracy", "Coverage", "False positive rate", "False negative rate"):
            self.assertEqual(missing[label], "-")
        positive = dict(stats_view.advisor_metrics([sample(1, True)]))
        self.assertEqual(positive["False positive rate"], "-")
        self.assertEqual(positive["False negative rate"], "0.0%")

    def test_overview_uses_evaluation_date_not_worker_start(self):
        rows = [sample(0.8, True, age=age) for age in (0, 6, 7, 29, 30)]
        ranges = stats_view.view([], 0, TODAY.date(), advisor=rows)["ranges"]
        self.assertEqual([dict(r["metrics"])["Verified"] for r in ranges], ["5", "2", "4"])
        empty = stats_view.view([], 0, TODAY.date(), advisor=rows[-1:])["ranges"][1]
        self.assertNotIn("Decision Advisor", dict(empty["metrics"]))
