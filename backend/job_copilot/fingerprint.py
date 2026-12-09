"""A fingerprint of everything that decides what the models are asked and what Verification
lets through, so an Eval Run can tell whether it checked the current version."""

import hashlib
import inspect
from functools import cache

from job_copilot import claims, filter, form_answers, pack_writing, profile, rating


@cache
def _verification_source() -> str:
    """Verification's code, read from disk once: it can't change while the app runs."""
    return "\0".join(
        [
            inspect.getsource(claims),
            inspect.getsource(pack_writing.verify),
            inspect.getsource(pack_writing._judgements),
        ]
    )


def current() -> str:
    """Changes whenever a prompt or the Verification code changes."""
    parts = [
        filter.FACTS_PROMPT,
        rating.PROMPT,
        rating.JUDGE_PROMPT,
        pack_writing.RESUME_PROMPT,
        pack_writing.COVER_LETTER_PROMPT,
        pack_writing.VERIFY_PROMPT,
        form_answers.FORM_PROMPT,
        profile.EXTRACTION_PROMPT,
        _verification_source(),
    ]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()
