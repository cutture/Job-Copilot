"""Personal data never reaches LangSmith, whatever the environment says."""

import os
import subprocess
import sys

import pytest

# Each entry point starts as Docker starts it: a fresh process, so LangSmith reads the setting
# for the first time after the app's modules are imported, as it does in the real app.
CHECK = """
import importlib, sys
importlib.import_module(sys.argv[1])
from langsmith import utils
print(utils.tracing_is_enabled())
"""


@pytest.mark.parametrize("entry_point", ["job_copilot.api", "job_copilot.worker"])
def test_langsmith_tracing_stays_off_even_when_the_environment_turns_it_on(
    entry_point: str,
) -> None:
    env = {
        **os.environ,
        "LANGSMITH_TRACING": "true",
        "LANGCHAIN_TRACING_V2": "true",
        "LANGSMITH_API_KEY": "invented-key",
    }
    ran = subprocess.run(
        [sys.executable, "-c", CHECK, entry_point],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=True,
    )
    assert ran.stdout.strip().splitlines()[-1] == "False"
