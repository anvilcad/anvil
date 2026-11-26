import os
import tempfile

# tests never touch the user's data dir
os.environ.setdefault("ANVIL_DATA", tempfile.mkdtemp(prefix="anvil-test-"))


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _residuals_within_their_tolerances(monkeypatch):
    """Every solve in the suite: each reported residual is within the tolerance reported beside it
    (helpers.residual_violations). A wrong tolerance field fails the test that produced it, so the oracle
    catches it on whatever path the field comes from."""
    from helpers import residual_violations
    from anvil_engine.study import StudyRun
    orig = StudyRun.solve

    def solve(self, *a, **k):
        r = orig(self, *a, **k)
        bad = residual_violations(r)
        assert not bad, f"{self.sid}: " + "; ".join(bad)
        return r

    monkeypatch.setattr(StudyRun, "solve", solve)
