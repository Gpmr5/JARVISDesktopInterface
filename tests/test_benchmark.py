import unittest
from unittest.mock import Mock

from app.backend import BackendError
from app.benchmark import CASES, measure, read_cases, recommend, score, summary


class BenchmarkTests(unittest.TestCase):
    def test_benchmark_has_twenty_cases_and_four_categories(self):
        cases = read_cases(CASES)
        self.assertGreaterEqual(len(cases), 20)
        self.assertEqual(len({case["category"] for case in cases}), 4)
        self.assertTrue(any("context" in case for case in cases))

    def test_language_and_relevance_are_independent(self):
        case = next(case for case in read_cases(CASES) if case["id"] == "Q01")
        self.assertTrue(score(case, "Нэг цагт 60 минут байдаг.")["relevant"])
        self.assertTrue(score(case, "Нэг цагт 50 минут байдаг.")["mongolian"])
        self.assertFalse(score(case, "Нэг цагт 50 минут байдаг.")["relevant"])
        self.assertFalse(score(case, "There are sixty minutes in an hour.")["mongolian"])

    def test_partial_reply_is_not_counted_as_complete(self):
        case = next(case for case in read_cases(CASES) if case["id"] == "Q01")
        backend = Mock()
        ollama = Mock()

        def interrupted(_conversation, _request, _prompt, on_delta):
            on_delta("Нэг цагт ")
            raise BackendError("Тасарлаа")

        backend.send.side_effect = interrupted
        row = measure(backend, ollama, "test:1", case, "cold")
        ollama.set_residency.assert_called_once_with("test:1", warm=False)
        self.assertEqual(row["partial"], "Нэг цагт ")
        self.assertEqual(row["error"], "Тасарлаа")
        self.assertIsNotNone(row["first_text_s"])
        totals = summary([row], 1)
        self.assertEqual(totals["complete"], 0)
        self.assertIsNone(totals["first_s"])

    def test_recommendation_prefers_quality_over_speed(self):
        rows = [
            {"reply": "Агуулга", "route": "model", "phase": "warm", "mongolian": True,
             "relevant": True, "first_text_s": 3, "total_s": 5},
            {"reply": "Агуулга", "route": "model", "phase": "warm", "mongolian": True,
             "relevant": False, "first_text_s": 1, "total_s": 2},
        ]
        larger = {"model": "larger:1", "finished": True, "results": rows[:1] * 2}
        faster = {"model": "faster:1", "finished": True, "results": rows}
        self.assertIsNone(recommend({"profiles": [larger]}))
        self.assertIs(recommend({"profiles": [larger, faster]}), larger)
