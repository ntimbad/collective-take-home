"""Optional LLM tier. Off unless SUGGEST_LLM_ENABLED=true. Gets only merchant, description, amount and
direction, and its answer is constrained to our category list. Tests use a fake client, never this one."""

import json
from typing import Protocol

from .. import categories

MODEL = "claude-opus-5-5"


class Classifier(Protocol):
    def classify(self, merchant: str, description: str, amount_cents: int, direction: str) -> str | None: ...


class ClaudeClassifier:
    def __init__(self):
        import anthropic  # imported here so the app runs without it when the tier is off

        # Credentials come from the environment (ANTHROPIC_API_KEY). Short timeout, no retries:
        # this runs inside the inbox request, and no suggestion is better than a slow page.
        self.client = anthropic.Anthropic(timeout=10.0, max_retries=0)

    def classify(self, merchant, description, amount_cents, direction):
        response = self.client.beta.messages.create(
            model=MODEL,
            max_tokens=1024,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",  # on a refusal, the API retries on a fallback model
            output_config={
                "effort": "low",
                "format": {
                    "type": "json_schema",
                    "schema": {
                        "type": "object",
                        "properties": {"category": {"type": "string", "enum": categories.CATEGORIES}},
                        "required": ["category"],
                        "additionalProperties": False,
                    },
                },
            },
            messages=[
                {
                    "role": "user",
                    "content": (
                        "Pick the bookkeeping category for this transaction of a self-employed person.\n"
                        f"Merchant: {merchant}\nDescription: {description}\n"
                        f"Amount: {amount_cents / 100:.2f} USD ({direction})"
                    ),
                }
            ],
        )
        if response.stop_reason == "refusal":
            return None
        text = next((b.text for b in response.content if b.type == "text"), None)
        return json.loads(text)["category"] if text else None


def default_client() -> Classifier:
    return ClaudeClassifier()
