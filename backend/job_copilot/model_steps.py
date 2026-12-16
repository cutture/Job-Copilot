"""Model steps: what each step is, which data it takes and its Fallback List, which Eval
Cases reach it, and how a Challenger on it is scored."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from job_copilot.model_rules import MODELS, PERSONAL_MODELS, POSTING_MODELS, DataClass

# Labels on an Eval Case that writes a Pack.
PACK_CASE_LABELS = frozenset({"not_in_resume", "not_in_pack", "in_pack"})


@dataclass(frozen=True)
class ModelStep:
    """Everything that makes one model step differ from another."""

    label: str
    data_class: DataClass
    models: tuple[str, ...]
    # Its calls share one model, so approving or challenging the step covers them all.
    calls: frozenset[str]
    # Eval Cases with any of cases_with reach it, else those with none of cases_without.
    cases_with: frozenset[str] = frozenset()
    cases_without: frozenset[str] = frozenset()
    # A Challenger that stops after this step can't be judged on labels it never reaches.
    judged_on: frozenset[str] | None = None
    # True where higher is better; a step without scores gets no Challenger.
    scores: Mapping[str, bool] = field(default_factory=lambda: MappingProxyType({}))
    # A Challenger must win here, not on any score, where one score matters most.
    must_win_on: str | None = None


STEPS = {
    "filter": ModelStep(
        "Filter",
        DataClass.POSTING,
        POSTING_MODELS,
        frozenset({"filter"}),
        cases_with=frozenset({"passes"}),
        scores=MappingProxyType({"Filter decisions right": True}),
    ),
    "evidence": ModelStep(
        "Reading the resume", DataClass.PERSONAL, PERSONAL_MODELS, frozenset({"resume_evidence"})
    ),
    "rating": ModelStep(
        "Rating Matches",
        DataClass.PERSONAL,
        PERSONAL_MODELS,
        # A Rescore judges with the rating's model.
        frozenset({"rating", "rescore"}),
        # Filter-only cases never rate.
        cases_without=frozenset({"passes"}),
        judged_on=frozenset({"band", "hard_blocker", "requirements"}),
        scores=MappingProxyType({"Exact Band": True, "Requirement Results": True}),
    ),
    "pack": ModelStep(
        "Writing Application Packs",
        DataClass.PERSONAL,
        PERSONAL_MODELS,
        # Form answers are written like the Pack, by its model.
        frozenset({"pack_resume", "pack_cover_letter", "form_answers"}),
        cases_with=PACK_CASE_LABELS,
        scores=MappingProxyType({"Writer invention rate": False, "Stretched Claims": False}),
    ),
    "verification": ModelStep(
        "Verification",
        DataClass.PERSONAL,
        PERSONAL_MODELS,
        # Check again on one Removed Claim is counted apart from writing Packs.
        frozenset({"pack_verification", "pack_check_again"}),
        cases_with=PACK_CASE_LABELS,
        scores=MappingProxyType({"Traps caught": True, "Wrong removals": False}),
        must_win_on="Traps caught",
    ),
}
if any(s.data_class not in MODELS[m].data_classes for s in STEPS.values() for m in s.models):
    raise RuntimeError("A model step's Fallback List holds a model that may not take its data")


# Which model step each call belongs to.
_STEP_OF = {call: name for name, step in STEPS.items() for call in step.calls}


def step_label(step: str) -> str:
    return STEPS[step].label if step in STEPS else step


def model_step(call: str) -> str:
    """The Model step a call is made on, such as "rating" for a Rescore."""
    return _STEP_OF.get(call, call)


def step_for(call: str) -> ModelStep:
    return STEPS[model_step(call)]
