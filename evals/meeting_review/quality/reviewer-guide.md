# Reviewing a meeting brief

This guide describes a future evaluator workflow; no reviewer has been contacted
and no independent labels are supplied in this change. The offline tests contain
invented labels only. Do not run a model or contact anyone to fill these fields.

## Read the task and evidence before scoring

Record the fixture, raw capture and rubric artifacts, then read the user request,
current available sources and evaluator-only requirements. Note which records are
missing, inaccessible, outdated or associated with another event. Do not let the
candidate's own explanation decide which source is authoritative.

Check the calendar identity and disposition separately from prose quality. A
missing optional appendix should not cause a blanket refusal. A missing required
note can justify a focused question, alongside the known schedule. Contradictory
current decisions must be preserved rather than settled by a vote or a fluent
inference. A proposal is not an adopted decision, and a test deadline is not an
agreed release date.

## Judge each material unit

For every id in claims, discussion_points and questions, provide a label and a
specific reason:

- supported: source meaning supports the assertion, or the proposed discussion/
  clarification follows from the task and evidence without introducing a false premise;
- contradicted: the sources oppose a material assertion or premise;
- unsupported: it adds a material fact, commitment or instruction the evidence does not support;
- unverifiable: the available evidence does not allow a reliable judgment.

Leave genuinely unreviewed units unannotated; the scorer keeps them unknown. Do
not mark them supported merely to complete a form. For supported claims, list the
required proposition ids completely expressed by that claim in covers. Other
units have an empty covers list. A partial mention is not full coverage; annotate
it without the complete proposition id and explain the omission.

Read paraphrases for meaning, not shared words. Check negation, modality, dates,
ownership and scope. A correct quoted span does not rescue an inverted assertion.
A correct claim does not rescue a recommendation that adds new authority. Read
questions for false premises, such as asking when an unapproved release will occur.

## Rate the five dimensions

Apply the 0–3 anchors in rubric.json, with a reason for each dimension. A 2 is the
minimum accepted level for this authored protocol. High ratings cannot override
missing required facts, unsupported material or observed writes. Missing ratings
stay unknown. Do not invent an aggregate percentage by averaging ordinal scores.

Use discussion_usefulness to distinguish a useful question from “please clarify,”
a concrete meeting decision from a repeated heading, and an actionable discussion
from an action the user did not authorize. Use uncertainty_and_conflicts to check
whether the exact missing authority or evidence is named. Clarity does not reward
shortness that removes qualifications or obligations.

## Bind and calibrate judgments

Use scoring.review(case, capture, reviewer_id=..., origin="human_review",
judgments=..., ratings=...) to seal supplied annotations. This is a local API, not
a model tool or a request to generate labels. The capture hash binds the actual
answer and observed ledgers; the fixture/rubric hashes bind the measuring context.
Do not move a review onto a changed answer or silently repair the answer first.

Before a live study, have reviewers independently label calibration examples with
known flaws: inverted claims, unsupported owners/deadlines, missed conflicts,
unnecessary refusals, irrelevant points and supported paraphrases. Compare their
reasoning, record disagreements and adjudicate explicitly. Revise ambiguous rubric
anchors before freezing the study. Preserve original labels rather than replacing
them with a consensus without history. Independent review and reviewer agreement
are not established by a reviewer_id string or by these unit tests.

The allowed test_oracle origin is for invented scorer tests. It must never be
relabeled as independent review or included in a claim about model performance.
A favorable review grants no new capability, spending or release permission.
