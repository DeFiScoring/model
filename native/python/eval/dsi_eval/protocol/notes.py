"""Reply instructions that end every prompt. They are boilerplate, so the contamination scan removes exactly these texts."""

REPAIR_NOTE = (
    'Return the complete new text of every file you change, as {"files": {"path": "text"}}. Do not add files or dependencies. '
    "Existing behaviour that the issue does not mention must stay the same."
)
ANSWER_NOTE = (
    'Reply with one JSON object: {"answer": {…}} holding exactly the listed fields, or {"abstain": "<reason>"} where the task allows it. '
    "A decimal(n) field is a string with exactly n decimals. Lists are in ascending text order unless the task says otherwise."
)


def without_notes(prompt: str) -> str:
    for note in (REPAIR_NOTE, ANSWER_NOTE):
        prompt = prompt.replace(f"\n\n{note}", "", 1)
    return prompt
