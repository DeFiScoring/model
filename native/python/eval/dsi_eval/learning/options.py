"""Ways to close a gap, from the simplest to the most complex.

Another method enters with a reviewed change, in its place in the order. Provisional until the owner decides.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Option:
    option: str
    changes_weights: bool
    right: str  # the purpose that a record must permit, see rights.py
    what: str
    shown_by: str
    compute: str
    rollback: str


OPTION_DETAILS = (
    Option(
        "prompt-constraint",
        False,
        "prompt-example",
        "A clearer instruction or output format.",
        "Paired comparison with the unchanged prompt at equal budget.",
        "Inference only.",
        "Restore the previous prompt digest.",
    ),
    Option(
        "deterministic-tool",
        False,
        "tool-fixture",
        "Compute or look up the answer instead of generating it.",
        "The tool agrees with an independent reference on every mandatory case.",
        "Development machine.",
        "Remove the tool from the registry; tasks go back to abstention.",
    ),
    Option(
        "retrieval",
        False,
        "retrieve",
        "Find better evidence: index coverage, exact lookup, ranking.",
        "Recall and citation precision rise at a fixed context size.",
        "Index build; embedding only with a qualified local embedder.",
        "Restore the previous index and release digests.",
    ),
    Option(
        "context-assembly",
        False,
        "retrieve",
        "Select, order and trim the same evidence differently.",
        "The same evidence, packed differently, passes more families.",
        "Inference only.",
        "Restore the previous packing configuration.",
    ),
    Option(
        "specialist-routing",
        False,
        "prompt-example",
        "Send the task to a narrower role with its own checks and reviewer.",
        "A gain against one specialist at equal total budget, reviewer calls included.",
        "Inference only, more calls per task.",
        "Send the task kind back to the single route.",
    ),
    Option(
        "adapter",
        True,
        "train-experiment",
        "Fine-tune a small adapter on admitted examples.",
        "A gain on fresh families, without one lost guarded case.",
        "Measured on the qualified machine before the budget is approved.",
        "Unload the adapter; base weights stay unchanged.",
    ),
    Option(
        "full-fine-tune",
        True,
        "train-experiment",
        "Change all weights of a local base model.",
        "As for an adapter, and the licence permits derivatives.",
        "As for an adapter, and larger.",
        "Serve the earlier model digest again.",
    ),
    Option(
        "distillation",
        True,
        "train-experiment",
        "Train a smaller model on the outputs of a permitted local teacher.",
        "As for an adapter, and the student beats the same student without the teacher.",
        "Teacher generation and student training.",
        "Serve the earlier model digest again.",
    ),
)
OPTIONS = tuple(o.option for o in OPTION_DETAILS)
WEIGHT_CHANGING = tuple(o.option for o in OPTION_DETAILS if o.changes_weights)
RIGHT_FOR = {o.option: o.right for o in OPTION_DETAILS}
