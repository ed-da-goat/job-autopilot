"""Dataclasses shared between the detect/classify/resolve/digest steps."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field


@dataclass
class FieldSpec:
    """One form field as scraped from the page (no live element reference)."""

    selector: str
    kind: str  # text|email|tel|url|number|textarea|select|radio|checkbox|file|unknown
    label: str = ""
    name: str = ""
    elem_id: str = ""
    autocomplete: str = ""
    placeholder: str = ""
    required: bool = False
    options: list[str] = field(default_factory=list)
    # A react-select's menu as a user sees it (fill.capture_menu_options): the option texts, or
    # [] when they could not be read. Kept apart from `options` so the rules that read a select's
    # or radio's options never treat a scanned menu as one; only the student's own per-job
    # answer (solve._job_answer, provenance.job_source) reads it.
    menu_options: list[str] = field(default_factory=list)
    multi: bool = False  # a react-select that takes several options
    # Reading the menu changed (or could not confirm) the field's committed value: nothing about
    # it is trusted, so no answer is filled and it is left to the student.
    disturbed: bool = False
    # The nearest group heading above the field (a fieldset legend, a labelled group, or the
    # closest h2-h4 or section label in the form): "" when there is none.
    section: str = ""
    # Every group heading around it, innermost to outermost (`section` is the first). A heading
    # that names someone else anywhere in the chain counts.
    sections: list[str] = field(default_factory=list)
    # An Ashby widget the scan could place under no heading: where it sits is not known.
    section_unknown: bool = False
    # The box's own character limit (maxlength), 0 when it has none or the scan did not read one.
    maxlength: int = 0
    # The same label appears more than once on this form (questions.assign_contexts); `context`
    # tells it apart ("" when nothing does, and then no per-job answer is used for it).
    dup_label: bool = False
    context: str = ""

    def section_text(self) -> str:
        """All its headings in one string, for the check on who a group is about."""
        return " | ".join([*self.sections, self.section])

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Resolution:
    """What we decided to do with a field: fill it, upload to it, ask the
    human, or skip it outright."""

    field: FieldSpec
    semantic_key: str | None
    action: str  # fill|upload|ask|skip|check
    value: str | None = None
    reason: str = ""
    draft: bool = False  # True when `value` was drafted by tailor_answers.py,
    # never confirmed by the candidate or classify()/mapper.py — flagged for review.
    # The one other answer fill.py may try, and only on a react-select whose menu
    # has no option for `value` at all: the stored country, for a question that
    # asks where the applicant is (solve._residence_country). None everywhere else.
    fallback_value: str | None = None
    # A pick rule for a react-select whose options solve.py cannot see (a Greenhouse
    # degree, discipline or confirmation list): fill.py opens the menu, reads the
    # options and commits the one solve.pick_option(option_rule, option_args, options)
    # names, and fails the field when it names none. Empty everywhere else.
    option_rule: str = ""
    option_args: list[str] = field(default_factory=list)
    # Where `value` came from (apply_assist/provenance.py): "stored", "standing", "resume",
    # "derived" or "eeo_decline" when the student's own words or file stand behind it, "draft"
    # for AI text, and "" when nothing is known. Click mode refuses to submit any other value.
    source: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class FillOutcome:
    """Result of actually attempting to fill/upload a field in the browser
    layer, including the readback value used to verify the fill stuck."""

    field: FieldSpec
    semantic_key: str | None
    value: str
    readback: str
    committed: bool
    error: str = ""
    # The react-select option text this fill committed with Tab ("" when no Tab
    # was pressed). Only fill.py's read-back check uses it.
    picked: str = ""
    # Carried over from the Resolution that produced this fill (see Resolution.source).
    source: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class TriageDigest:
    """Full summary of one application-form pass, ready to render."""

    posting_id: int
    url: str
    ats: str | None
    filled: list[FillOutcome]
    residual: list[Resolution]
    skipped: list[Resolution]
    errors: list[str]
    # Proposed-but-not-typed AI answers awaiting per-draft approval; never
    # typed into the form without explicit human confirmation.
    drafts: list[Resolution] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict())
