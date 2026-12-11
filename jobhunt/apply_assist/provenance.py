"""Where every answer typed into a form came from.

Click mode (the lane submitting for the student) may only send values the student can
stand behind. Each fill, upload or tick the resolver decides is tagged with one source:

- "stored": an answer the student gave (application_answers, plus the posting's own facts).
- "standing": a value from the student's [standing_answers] table.
- "resume": the resume file the student provided, uploaded as it is.
- "derived": computed only from those (a first name split from the full name, a formatted
  phone, a GPA read off the stored degree line, a country taken from the stored location).
- "eeo_decline": the "decline to self-identify" option of a demographic question.

Anything else is untagged ("") or "draft" (AI-written), and the submit gate refuses to
click while one is on the form. Default deny: a rule added to solve.py without a branch
here is blocked, not trusted. Tagging is by the key the resolver named and by what the
student actually stored for it, never by the value's shape.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from jobhunt.apply_assist.schema import Resolution

ALLOWED_SOURCES = frozenset({"stored", "standing", "resume", "derived", "eeo_decline"})

DEMOGRAPHIC_KEYS = frozenset({"gender", "race_ethnicity", "veteran_status", "disability_status"})
# Keys whose value is a constant of the lane, never something the student said: a consent
# or acknowledgment ("I agree"), an SMS opt-out ("No"). Blocked unless the student stored it.
CONSTANT_KEYS = frozenset({"consent", "acknowledgment", "sms_optin"})
# key -> the stored answers it is computed from (any one of them must exist).
DERIVED_FROM: dict[str, tuple[str, ...]] = {
    "first_name": ("full_name", "last_name"),
    "last_name": ("full_name", "first_name"),
    "full_name": ("first_name", "last_name"),
    "preferred_name": ("first_name", "full_name"),
    "gpa": ("degree",),
    "field_of_study": ("degree",),
    "degree_completed": ("degree",),
    "residence_country": ("country",),
    "based_in": ("location", "address_city"),
    "currently_in_nyc": ("location", "address_city"),
    "state_resident": ("address_state", "location"),
    "sponsorship_type": ("sponsorship",),
    "skills": ("resume_skills",),
    "work_location": ("work_location",),
    "desired_location": ("desired_location",),
    "prior_relationship": ("worked_here", "applied_before"),
}
# key -> the standing answer that settles it.
STANDING_KEYS = frozenset(
    {"start_availability", "startup_experience", "salary_expectation", "bonus_expectation",
     "start_date", "school"}
)


def _standing_values() -> dict[str, Any]:
    try:
        from jobhunt import eligibility

        st = eligibility.user_preferences().standing_answers
    except Exception:  # noqa: BLE001 - no readable standing answers means none stand behind anything
        return {}
    values: dict[str, Any] = dict(st.rule_answers())
    values["start_availability"] = st.earliest_start
    values["start_date"] = st.earliest_start
    values["startup_experience"] = True if st.founder_experience is True else None
    values["salary_expectation"] = st.salary
    values["bonus_expectation"] = st.bonus
    values["school"] = st.school or st.education_text
    return values


# The expected-graduation answers (an education end date, "anticipated graduation date"):
# read off the setup's graduation month or the stored degree line.
GRADUATION_KEYS = frozenset({"education_end_month", "education_end_year", "graduation_date"})


def _graduation_known(answers: dict[str, str]) -> bool:
    from jobhunt.apply_assist import solve

    return solve._graduation_month_year(answers) is not None


def _says_not_applicable(value: str | None) -> bool:
    from jobhunt.apply_assist import solve

    return solve._NOT_APPLICABLE_RE.fullmatch(solve._plain(value or "").strip(" .*")) is not None


def _bachelor_only(answers: dict[str, str]) -> bool:
    """"Not Applicable" for a master's or doctorate stands behind a bachelor's in progress."""
    from jobhunt.apply_assist import solve

    return solve._pursuing_bachelor_only(answers)


def _has(answers: dict[str, str], key: str) -> bool:
    return bool(str(answers.get(key) or "").strip())


def source_of(res: Resolution, answers: dict[str, str], resume_path: str | None) -> str:
    """The source behind one resolution, or "" when nothing allowed stands behind it."""
    if res.draft:
        return "draft"
    key = res.semantic_key or ""
    if res.action == "upload":
        return "resume" if key == "resume" and resume_path and res.value == resume_path else ""
    if res.action not in ("fill", "check"):
        return ""
    if key in DEMOGRAPHIC_KEYS:
        return "eeo_decline" if res.option_rule == "decline" or _is_decline(res.value) else ""
    if res.option_rule == "not_applicable" or (
        key in GRADUATION_KEYS | {"gpa"} and _says_not_applicable(res.value)
    ):
        return "standing" if _bachelor_only(answers) else ""
    if key in GRADUATION_KEYS:
        return "derived" if _graduation_known(answers) else ""
    standing = _standing_values()
    if key == "pronouns" and standing.get("pronouns"):
        return "standing"
    if res.action == "check":
        return "standing" if "(standing answer)" in res.reason and standing else ""
    if key in CONSTANT_KEYS:
        return "stored" if _has(answers, key) else ""
    if key in STANDING_KEYS and standing.get(key) is not None and not _has(answers, key):
        return "standing"
    if key in standing and key not in DERIVED_FROM and standing[key]:
        return "standing"
    if _has(answers, key):
        return "stored"
    if any(_has(answers, base) for base in DERIVED_FROM.get(key, ())):
        return "derived"
    return ""


def _is_decline(value: str | None) -> bool:
    text = (value or "").casefold()
    return any(w in text for w in ("decline", "prefer not", "do not wish", "not to disclose"))


def annotate(
    resolutions: list[Resolution], answers: dict[str, str], resume_path: str | None
) -> list[Resolution]:
    """The same resolutions, each carrying its source."""
    return [replace(res, source=source_of(res, answers, resume_path)) for res in resolutions]
