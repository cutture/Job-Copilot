"""Model rules: which models may receive which data, and what each costs.

Only models listed here can be called. Every call goes through the gateway, which checks
these rules first.
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum

PER_TOKEN = Decimal("0.000001")


class DataClass(Enum):
    POSTING = "posting"
    PERSONAL = "personal"


@dataclass(frozen=True)
class ModelRule:
    data_classes: frozenset[DataClass]
    input_usd_per_million: Decimal = Decimal(0)
    output_usd_per_million: Decimal = Decimal(0)
    # Its terms allow training on what it receives: posting text only, contact details stripped.
    may_train: bool = False


HAIKU = "anthropic/claude-haiku-5-5"
SONNET = "anthropic/claude-sonnet-5-5"
GROQ_POSTING = "groq/openai/gpt-oss-20b"
CLOUDFLARE_POSTING = "cloudflare/@cf/openai/gpt-oss-20b"
GROQ_PERSONAL = "groq/openai/gpt-oss-120b"
CLOUDFLARE_PERSONAL = "cloudflare/@cf/openai/gpt-oss-120b"
_POSTING_AND_PERSONAL = frozenset({DataClass.POSTING, DataClass.PERSONAL})
# Free models whose terms allow training, checked live as research/free-backup-models.md says.
GEMINI_POSTING = "gemini/gemini-3.5-flash-lite"
OPENROUTER_POSTING = "openrouter/nvidia/nemotron-3.5-super-vl:free"
MISTRAL_POSTING = "mistral/mistral-small-2603"
_MAY_TRAIN = ModelRule(frozenset({DataClass.POSTING}), may_train=True)

# Only models listed here can be called. Re-check prices and terms before adding one. Personal
# data goes only to models whose terms rule out training on it: never add one that may train.
MODELS = {
    GROQ_POSTING: ModelRule(frozenset({DataClass.POSTING})),
    CLOUDFLARE_POSTING: ModelRule(frozenset({DataClass.POSTING})),
    HAIKU: ModelRule(_POSTING_AND_PERSONAL, Decimal("0.10"), Decimal("0.50")),
    # A Challenger the owner runs by hand: 20 times Haiku's price.
    SONNET: ModelRule(_POSTING_AND_PERSONAL, Decimal("2.00"), Decimal("10.00")),
    # Groq production models with Zero Data Retention on, which the person confirms on Settings.
    GROQ_PERSONAL: ModelRule(_POSTING_AND_PERSONAL),
    # Plain Workers AI inference, never through Cloudflare AI Gateway, which can log requests.
    CLOUDFLARE_PERSONAL: ModelRule(_POSTING_AND_PERSONAL),
    # Free tiers whose terms allow training: posting text only, and never an opt-in to more.
    GEMINI_POSTING: _MAY_TRAIN,
    OPENROUTER_POSTING: _MAY_TRAIN,
    MISTRAL_POSTING: _MAY_TRAIN,
}
if any(r.may_train and DataClass.PERSONAL in r.data_classes for r in MODELS.values()):
    raise RuntimeError("A model that may train on data is listed for personal data")

# How a model is named to the person, on a Pack and the Eval Runs page.
MODEL_NAMES = {
    GROQ_POSTING: "Groq gpt-oss-20b (free)",
    CLOUDFLARE_POSTING: "Cloudflare gpt-oss-20b (free)",
    HAIKU: "Claude Haiku 5.5",
    SONNET: "Claude Sonnet 5.5",
    GROQ_PERSONAL: "Groq gpt-oss-120b (free)",
    CLOUDFLARE_PERSONAL: "Cloudflare gpt-oss-120b (free)",
    GEMINI_POSTING: "Gemini 3.5 Flash-Lite (free)",
    OPENROUTER_POSTING: "OpenRouter Nemotron 3.5 Super (free)",
    MISTRAL_POSTING: "Mistral Small (free)",
}

# Each provider that may receive personal data, by name, with its data policy.
_DATA_POLICIES = {
    "anthropic": ("Anthropic", "https://privacy.claude.com/"),
    "groq": ("Groq", "https://console.groq.com/docs/your-data"),
    "cloudflare": ("Cloudflare", "https://developers.cloudflare.com/workers-ai/platform/privacy/"),
}

# Fallback Lists: each step tries these in order and uses the first that can take the call.
PERSONAL_MODELS = (HAIKU, GROQ_PERSONAL, CLOUDFLARE_PERSONAL)
POSTING_MODELS = (
    GROQ_POSTING,
    CLOUDFLARE_POSTING,
    GEMINI_POSTING,
    OPENROUTER_POSTING,
    MISTRAL_POSTING,
)


def eligible(model: str, data_class: DataClass) -> bool:
    """Whether this model may ever receive this class of data."""
    rule = MODELS.get(model)
    return rule is not None and data_class in rule.data_classes


def _price_of(rule: ModelRule, input_tokens: int, output_tokens: int) -> Decimal:
    return PER_TOKEN * (
        input_tokens * rule.input_usd_per_million + output_tokens * rule.output_usd_per_million
    )


def price(model: str, input_tokens: int, output_tokens: int) -> Decimal:
    """What these tokens cost at this model's rates."""
    return _price_of(MODELS[model], input_tokens, output_tokens)


def model_name(model: str) -> str:
    return MODEL_NAMES.get(model, model)


def data_policy(model: str) -> tuple[str, str]:
    """The name of the provider that runs this model, and the link to its data policy."""
    return _DATA_POLICIES[model.split("/", 1)[0]]


def is_free(model: str) -> bool:
    """Whether the model costs nothing at its rates, so it never counts against the cap."""
    rule = MODELS[model]
    return not (rule.input_usd_per_million or rule.output_usd_per_million)
