"""A fingerprint of everything that decides what the models are asked and what Verification
lets through, so an Eval Run can tell whether it checked the current version."""

import hashlib
import inspect

from job_copilot import claims, filter, form_answers, pack_writing, profile, rating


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
        inspect.getsource(claims),
        inspect.getsource(pack_writing.verify),
        inspect.getsource(pack_writing._judgements),
    ]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()
