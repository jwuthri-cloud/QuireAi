"""Token estimates and cutting text to a budget.

There is no tokenizer on this machine, so sizes are estimated from characters. The exact totals shown
in the UI come from Claude's own usage report after each turn.
"""

import math

CHARS_PER_TOKEN = 3.5  # a little low for prose, about right for code and tables


def estimate(text: str) -> int:
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def clip(text: str, max_tokens: int, more: str) -> str:
    """Keeps the head and the tail of a text that is over budget. `more` says how to get the rest."""
    if estimate(text) <= max_tokens:
        return text
    budget = int(max_tokens * CHARS_PER_TOKEN)
    head, tail = int(budget * 0.7), int(budget * 0.3)
    cut = len(text) - head - tail
    note = f"[... {cut} characters cut here (about {math.ceil(cut / CHARS_PER_TOKEN)} tokens). {more}]"
    return f"{text[:head]}\n{note}\n{text[-tail:]}"
