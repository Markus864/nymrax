"""Second-opinion review before anything is published.

A different model (``model.review_provider`` / ``model.review_name``; falls back
to the main model) reads the draft against your house rules
(``07-Agent-Memory/RULES.md``) and returns one verdict:

* ``PASS``  - fine as written
* ``FIXED`` - small problems, corrected text returned
* ``HOLD``  - wrong facts, broken rules or unsafe: it must not be published

The approval gate runs this automatically for ``post_content`` requests when
``review.enabled`` is true (default). A HOLD never reaches the approval queue.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .. import config, models
from ..memory import vault

SYSTEM = """You review content before it is published under the owner's name.
Check: facts and technical accuracy, the house rules below, tone, spelling and grammar,
and anything embarrassing, unsafe or legally risky.
Answer in exactly this format:
VERDICT: PASS | FIXED | HOLD
NOTES: one or two lines on what you found
TEXT:
<the corrected text if FIXED, otherwise repeat the original>

House rules:
{rules}"""


@dataclass
class Review:
    verdict: str
    notes: str
    text: str

    def to_dict(self) -> dict[str, str]:
        return {"verdict": self.verdict, "notes": self.notes, "text": self.text}


def enabled() -> bool:
    return bool(config.load().get("review.enabled", True))


def review(text: str, *, kind: str = "post") -> Review:
    rules = vault.read(vault.RULES).strip() or "(no house rules written yet)"
    reply = models.chat(f"Content type: {kind}\n\n---\n{text}\n---", system=SYSTEM.format(rules=rules),
                        purpose="review", temperature=0.0, agent_id="review")
    m = re.search(r"VERDICT:\s*(PASS|FIXED|HOLD)", reply, re.I)
    verdict = m.group(1).upper() if m else ("PASS" if reply.strip().upper().startswith("PASS") else "HOLD")
    notes_m = re.search(r"NOTES:\s*(.+)", reply)
    text_m = re.search(r"TEXT:\s*\n(.*)", reply, re.S)
    fixed = text_m.group(1).strip() if (verdict == "FIXED" and text_m) else text
    return Review(verdict, notes_m.group(1).strip() if notes_m else reply.strip()[:300], fixed)
