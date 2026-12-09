import importlib
import pkgutil

import pytest

import job_copilot
from job_copilot import fingerprint


def test_every_prompt_is_in_the_fingerprint(monkeypatch: pytest.MonkeyPatch) -> None:
    # A new prompt left out of the fingerprint would change without starting an Eval Run.
    prompts = [
        (module, name)
        for info in pkgutil.iter_modules(job_copilot.__path__)
        for module in [importlib.import_module(f"job_copilot.{info.name}")]
        for name, value in vars(module).items()
        if name.endswith("PROMPT") and isinstance(value, str)
    ]
    assert len(prompts) >= 8
    before = fingerprint.current()
    for module, name in prompts:
        with monkeypatch.context() as patch:
            patch.setattr(module, name, getattr(module, name) + " Changed.")
            assert fingerprint.current() != before, f"{module.__name__}.{name}"
