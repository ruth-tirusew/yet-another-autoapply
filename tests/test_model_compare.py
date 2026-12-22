from src.db import list_match_runs, save_match_run
from src.llm.factory import get_pinned_model, pinned_model
from tests.helpers import TempDBTestCase


class MatchRunsTest(TempDBTestCase):
    def test_each_model_keeps_its_own_verdict(self):
        save_match_run("b1", 7, "groq", "m-a", score=80, recommendation="apply", user_id=1)
        save_match_run("b1", 7, "groq", "m-b", score=40, recommendation="skip", user_id=1)
        save_match_run("b1", 7, "groq", "m-a", score=82, recommendation="apply", user_id=1)

        runs = list_match_runs([7], user_id=1)[7]
        scores = {r["model"]: r["score"] for r in runs}
        assert scores == {"m-a": 82, "m-b": 40}

    def test_pinned_model_scopes_to_context(self):
        assert get_pinned_model() is None
        with pinned_model("groq", "m-a"):
            assert get_pinned_model() == ("groq", "m-a")
        assert get_pinned_model() is None
