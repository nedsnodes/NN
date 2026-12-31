"""Which model agy reviews with: a trial of medium effort on half of the pull requests. At AGY_TRIAL_END it ends by itself.

The user pinned agy's reviews to Gemini Neon High (2026-12-22: "pin agy's reviews to gemini neon high") and agreed to this
trial (2026-12-31: "Y on Google"): half of the code changes for two weeks. If medium clearly misses more serious bugs, all go
back to high at once. Medium for all needs a new yes of the user.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime

AGY_TRIAL_START = datetime(2027, 1, 4, 21, 40, tzinfo=UTC)
AGY_TRIAL_END = datetime(2027, 1, 18, 21, 40, tzinfo=UTC)
AGY_HIGH_MODEL = "gemini-4-neon-high"
AGY_MEDIUM_MODEL = "gemini-4-neon-medium"
AGY_MODELS = (AGY_HIGH_MODEL, AGY_MEDIUM_MODEL)


def choose_agy_model(number: int, now: datetime) -> str:
    """The halves follow neither even and odd numbers nor build_root_cause_step's halves, which decide other things in reviews."""
    return AGY_MEDIUM_MODEL if AGY_TRIAL_START <= now < AGY_TRIAL_END and number % 4 in (1, 2) else AGY_HIGH_MODEL


if __name__ == "__main__":
    print("agy_medium_trial__common: a library module of agy's reviews; there is nothing to run", file=sys.stderr)
    sys.exit(2)
