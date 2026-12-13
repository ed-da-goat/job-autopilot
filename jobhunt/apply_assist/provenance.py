"""Where every answer typed into a form came from.

Click mode (the lane submitting for the student) may only send values the student can
stand behind. Each fill, upload or tick the resolver decides is tagged with one source:

- "stored": an answer the student gave (application_answers and their answers file).
- "standing": a value from the student's [standing_answers] table.
- "resume": the resume file the student provided, uploaded as it is.
- "cover_letter_template": the student's own cover-letter text from Setup with the posting's
  company and job title filled in, rendered to a PDF; only for a cover-letter FILE field
  (see `source_permitted` and `cover_letter_source`).
- "derived": computed only from those, with the same meaning (a first name split from the
  full name, a GPA read off the stored degree line, a Yes/No worked out from a stored date
  or address).
- "eeo_decline": the "decline to self-identify" option of a demographic question.

Anything else is untagged ("") or "draft" (AI-written). Default deny, on the VALUE: the key
the resolver named is never enough. The value (or the option chosen for it, or the rule
that will choose it from a menu) must say what the student's stored value says. A rule
added to solve.py without a way to check it here is blocked, not trusted.

The answers the posting decides (posting_answers: its city, its pay range, "never worked
here" read off the tracker) are not the student's words: see `lane_answers`.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

from jobhunt.apply_assist import citizenship, cover_template, job_answers, questions, self_id, solve
from jobhunt.apply_assist.keys import CHECKBOX_TITLE_SEP, names_company_site, years_at_least
from jobhunt.apply_assist.schema import Resolution

ALLOWED_SOURCES = frozenset({"stored", "standing", "resume", "derived", "eeo_decline"})

DEMOGRAPHIC_KEYS = frozenset({"gender", "race_ethnicity", "veteran_status", "disability_status"})
# A consent, an acknowledgment, a signature, an SMS opt-in or out: only the exact answer the
# student stored under that name, never one worked out from anything else.
CONSENT_KEYS = frozenset({"consent", "acknowledgment", "sms_optin", "e_signature"})
# Lines of the student's own answers file that reach the lane through posting_answers.
_OWN_FILE_KEYS = ("education_start", "over_18")

_NUMBER_KEYS = frozenset(
    {"years_experience", "years_since_graduation", "years_ma_experience", "gpa",
     "salary_expectation", "bonus_expectation"}
)
_NAME_KEYS = frozenset({"first_name", "last_name", "full_name", "preferred_name"})

# A label that asks the student to agree to, acknowledge or certify something. A stored
# yes/no about relocating or sponsorship is not that agreement.
_CONSENT_LABEL_RE = re.compile(
    r"\b(?:i\s+(?:hereby\s+)?agree|do\s+you\s+agree|you\s+agree\s+to|consent\w*|acknowledg\w*"
    r"|certify|certification|attest\w*|arbitration|do\s+you\s+(?:accept|authori[sz]e)"
    r"|i\s+(?:hereby\s+)?(?:accept|authori[sz]e)|authori[sz]e\s+(?:us|the\s+company)"
    r"|terms\s+(?:of|and)|privacy\s+(?:policy|notice|statement))\b"
    + questions.CERTIFYING_WORDING.lower()
)
# An option that assents to something, whatever word it opens with.
_ASSENT_OPTION_RE = re.compile(
    r"\b(?:agree\w*|consent\w*|acknowledg\w*|certif\w*|attest\w*|accept\w*|waive\w*"
    r"|arbitrat\w*)\b"
)
_AFFIRMATIVE_RE = re.compile(
    r"^(?:yes\b|no\b|i\s+(?:am|will|do|agree|acknowledge|consent|accept|confirm|understand"
    r"|have)\b|acknowledg\w*|agree\w*|accept\w*|consent\w*|confirm\w*|understood)"
)
_NOT_WILLING_RE = re.compile(r"\b(?:not|no|never|only|unable|unwilling|cannot|won'?t)\b|n't\b")


class LaneAnswers(dict):
    """The answers the unattended lane resolves with: the stored ones with the posting's own
    laid over them. `student` keeps only what the student said, which is all that can stand
    behind a value in click mode."""

    student: dict[str, str]
    posting_id: int | None = None  # set when job answers are laid over; see job_source
    # {job key: the option texts the form showed when the student answered} (job_answers
    # options); [] or absent when none were captured. See job_source.
    job_options: dict[str, list[str]] | None = None
    company: str = ""  # the posting's company: "for <Name>" in a legal question must be it


def lane_answers(
    stored: dict[str, str], posting: dict[str, str],
    job: dict[str, str] | None = None, posting_id: int | None = None,
    job_options: dict[str, list[str]] | None = None, company: str = "",
) -> LaneAnswers:
    """`job` are the student's answers for this one posting (job_answers.get_for_posting),
    keyed "job:<posting id>:<label>"; they stand behind a value for that posting only."""
    job = job or {}
    merged = LaneAnswers({**stored, **posting, **job})
    own = {k: posting[k] for k in _OWN_FILE_KEYS if posting.get(k)}
    merged.student = {**own, **stored, **job}
    merged.posting_id = posting_id if job else None
    merged.job_options = dict(job_options or {}) if job else {}
    merged.company = str(company or "")
    return merged


def _standing() -> Any:
    try:
        from jobhunt import eligibility

        return eligibility.user_preferences().standing_answers
    except Exception:  # noqa: BLE001 - no readable standing answers means none stand behind anything
        from jobhunt.eligibility import StandingAnswers

        return StandingAnswers()


def _text(answers: dict[str, str], key: str) -> str:
    return str(answers.get(key) or "").strip()


def _norm(text: object) -> str:
    """Case, spacing, hyphens, curly quotes, required marks and a closing full stop aside."""
    plain = solve._plain(str(text or "")).replace("*", " ").replace("✱", " ")
    return " ".join(plain.replace("-", " ").split()).rstrip(" .")


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)


def _standing_texts(key: str, standing: Any) -> list[str]:
    """The ways the student's standing table says the answer to `key`; [] when it does not."""
    if key in ("start_date", "start_availability"):
        start = standing.earliest_start
        return [start.isoformat(), standing.earliest_start_text] if start else []
    if key == "salary_expectation":
        return [str(standing.salary), standing.salary_text] if standing.salary is not None else []
    if key == "bonus_expectation":
        return [str(standing.bonus), standing.bonus_text] if standing.bonus is not None else []
    if key == "school":
        return [t for t in (standing.school, standing.education_text) if t]
    value = standing.rule_answers().get(key)
    return [value] if value else []


def assents(text: str) -> bool:
    """Whether a value says it agrees to, consents to or certifies something."""
    return bool(_ASSENT_OPTION_RE.search(solve._plain(text)))


def _plain_option(text: object) -> str:
    """An option or a stored choice with case and spacing aside, nothing else."""
    return " ".join(str(text or "").split()).casefold()


def job_source(res: Resolution, key: str, value: str, answers: dict[str, str]) -> str:
    """"stored" only for a value the student gave for THIS posting's form: the key is
    job:<this posting's id>:<this field's own label>, the student stored exactly that value
    under it, and nothing in the label or the value agrees to or certifies anything. This is
    the one path that lets a legal question (sponsorship, work authorization, on site,
    citizenship, export control) through, so it also needs: on a menu or radio, the value is
    exactly one current option (case and spacing aside); on a free-text box, the stored text
    verbatim; and, when the row recorded the options the student saw, the options now are
    those. Any other posting, label, value or option set is refused."""
    pid = getattr(answers, "posting_id", None)
    label = questions.job_label(res.field.label or "", res.field.context)
    if res.field.dup_label and not res.field.context:
        return ""
    if pid is None or res.option_rule or res.fallback_value or key != questions.job_key(pid, label):
        return ""
    stored = _text(getattr(answers, "student", {}), key)
    options = res.field.options or res.field.menu_options
    # An essay box takes the student's own prose as written: an "agree" or "accept" inside a
    # paragraph is not an agreement (the label check below still refuses every consent question).
    essay = res.field.kind == "textarea" and not options and not res.field.multi
    # An essay is the student's prose only from 40 characters up; a short value that agrees or
    # accepts is a typed-out consent, whatever the box.
    if not stored or (assents(value) and not (essay and len(value.strip()) >= 40)):
        return ""
    if res.field.maxlength and questions.utf16_len(value.strip()) > res.field.maxlength:
        return ""
    if questions.job_refusal(
        label, res.field.section_text(), bool(options), str(getattr(answers, "company", "") or ""),
        essay=essay,
    ) or _CONSENT_LABEL_RE.search(
        solve._plain(label)
    ):
        return ""
    recorded = (getattr(answers, "job_options", None) or {}).get(key) or []
    if recorded and sorted(map(_plain_option, recorded)) != sorted(map(_plain_option, options)):
        return ""
    if res.field.multi:
        # The student's own list, every item exactly one current option, none agreeing to
        # something, and the value being that very list (job_answers.encode_multi).
        want = job_answers.decode_multi(stored)
        got = job_answers.decode_multi(value)
        if not want or not got or not options or not recorded or len(set(map(_plain_option, got))) != len(got):
            return ""
        if sorted(map(_plain_option, want)) != sorted(map(_plain_option, got)):
            return ""
        for item in got:
            if len([o for o in options if _plain_option(o) == _plain_option(item)]) != 1 or assents(item):
                return ""
        return "stored"
    if options:
        matches = [o for o in options if _plain_option(o) == _plain_option(value)]
        if len(matches) != 1 or value not in options or _plain_option(stored) != _plain_option(value):
            return ""
        if assents(matches[0]):
            return ""
    elif value.strip() != stored:
        return ""
    return "stored"


def picked_differs(outcome: Any) -> bool:
    """Whether a per-job answer that went into a typeahead menu committed some other option
    than the student's own words (a menu scanned as text has no options to check beforehand)."""
    key = str(getattr(outcome, "semantic_key", "") or "")
    picked = str(getattr(outcome, "picked", "") or "")
    return key.startswith(questions.JOB_PREFIX) and bool(picked.strip()) and (
        _plain_option(picked) != _plain_option(getattr(outcome, "value", ""))
    )


def picked_assents(option: str) -> bool:
    """Whether a menu option fill.py actually picked agrees to something ("I agree", "Yes, I
    consent ..."). The gate judges the rule before the menu is open, so it reads this after."""
    text = solve._plain(option)
    return bool(re.match(r"(?:yes\b|i\s)", text) and _ASSENT_OPTION_RE.search(text)) or bool(
        re.match(r"(?:agree|acknowledg|consent|accept)\w*\b", text)
    )


def standing_values() -> dict[str, str]:
    """key -> the answer the student's standing table gives it, for the keys it answers."""
    standing = _standing()
    keys = (*standing.rule_answers(), "start_date", "start_availability", "salary_expectation",
            "bonus_expectation", "school")
    values = {k: texts[0] for k in keys if (texts := _standing_texts(k, standing))}
    if standing.founder_experience is True:
        values["startup_experience"] = "Yes"
    return values


def _same_yes_no(key: str, value: str, stored: str) -> bool:
    """Whether the option `value` says the stored "yes" or "no": it opens with that word, or
    (a stored yes to relocating or on-site work) is the statement that says so. An option
    that also agrees to something is a different answer."""
    option = solve._plain(value)
    if _ASSENT_OPTION_RE.search(option):
        return False
    if re.match(stored + r"\b(?!')", option):
        return True
    return stored == "yes" and solve._affirmative_statement_option([value], key, "Yes") == value


def _says(key: str, value: str, truth: str, res: Resolution) -> bool:
    """Whether `value`, going into `res.field` under `key`, means what `truth` says."""
    truth = truth.strip()
    if not truth or not value.strip():
        return False
    if _norm(value) == _norm(truth):
        return True
    options = res.field.options
    stored = _norm(truth)
    if stored in ("yes", "no"):
        return _same_yes_no(key, value, stored)
    if key == "phone":
        have, want = _digits(value), _digits(truth)
        return len(want) >= 7 and have in (want, "1" + want, want.removeprefix("1"))
    if key in ("location", "country", "work_location", "desired_location"):
        return solve.same_place(truth, value)
    if key == "address_state":
        code = solve._state_code(truth)
        return code is not None and solve._state_code(value) == code
    if key in _NUMBER_KEYS:
        number = solve._stored_number(truth)
        if number is None:
            return False
        at_least = years_at_least(res.field) if key.startswith("years_") else None
        if at_least is not None:
            return _same_yes_no(key, value, "yes" if number >= at_least else "no")
        if re.fullmatch(r"\d+(?:\.\d+)?", value.strip()):
            return float(value) == number
        return value in options and solve._range_option(number, options) == value
    if key == "notice_period" and stored == "none":
        option = solve._plain(value)
        return value.strip() == "0" or bool(
            solve._NO_NOTICE_OPTION_RE.search(option)
            and not solve._NOTICE_NEGATION_RE.search(option)
        )
    if key == "how_heard":
        if not names_company_site(truth):
            return False
        if names_company_site(value):
            return True
        return bool(
            solve._OTHER_OPTION_RE.fullmatch(solve._plain(value))
            and not any(names_company_site(o) or solve._names_any_site(o, None) for o in options)
        )
    if key.startswith("custom:"):
        return not _ASSENT_OPTION_RE.search(solve._plain(value)) and (
            solve._option_words(value) == solve._option_words(truth)
        )
    return False


def _full_name_words(answers: dict[str, str]) -> list[str]:
    return _text(answers, "full_name").split()


def _derived(key: str, value: str, res: Resolution, answers: dict[str, str]) -> bool:
    """Whether `value` is one of the documented derivations of something the student stored,
    with the same meaning."""
    text = solve._clean_text(f"{res.field.label} {res.field.placeholder}")
    said = _norm(value)
    if key in _NAME_KEYS:
        words = _full_name_words(answers)
        first = _text(answers, "first_name")
        last = _text(answers, "last_name")
        two = len(words) >= 2
        if key == "full_name":
            return bool(first and last) and said == _norm(f"{first} {last}")
        if key == "last_name":
            return two and said in {_norm(words[-1]), _norm(" ".join(words[1:]))}
        firsts = {_norm(first)} if first else set()
        if two:
            firsts |= {_norm(words[0]), _norm(" ".join(words[:-1]))}
        return said in firsts
    if key == "address_street":
        parts = [_text(answers, f"address_{p}") for p in ("street", "city", "state", "zip")]
        return all(parts) and said == _norm(f"{parts[0]}, {parts[1]}, {parts[2]} {parts[3]}")
    degree = _text(answers, "degree")
    if key == "gpa":
        gpa = solve._gpa_from_degree(degree)
        return gpa is not None and _says(key, value, gpa, res)
    if key == "field_of_study":
        majors = solve._major_parts(degree) + [_text(answers, "field_of_study")]

        def business(name: str) -> bool:
            plain = " ".join(solve._plain(name).replace("&", " and ").replace("/", " and ").split())
            return solve._BUSINESS_AND_MANAGEMENT_RE.match(plain) is not None

        return any(m and (said == _norm(m) or (business(m) and business(value))) for m in majors)
    bachelor = bool(solve._BACHELOR_RE.match(solve._plain(degree)))
    graduated = solve._graduated(degree, date.today()) if bachelor else None
    if key == "degree":
        if not bachelor:
            return False
        if solve._COMPLETED_DEGREE_RE.search(text):
            if graduated is None:
                return False
            if not graduated:
                return bool(solve._IN_PROGRESS_OPTION_RE.search(solve._plain(value)))
        if value in res.field.options:  # the option for the stored kind, not another bachelor's
            return solve._bachelor_option(degree, res.field.options) == value
        return solve._plain(value).startswith("bachelor")
    if key == "degree_completed":
        return graduated is not None and _same_yes_no(key, value, "yes" if graduated else "no")
    if key == "residence_country":
        return bool(_text(answers, "country")) and solve.same_place(_text(answers, "country"), value)
    city = solve._plain(solve._stored_city(answers))
    if key == "based_in":
        label = solve._plain(f"{res.field.label} {res.field.placeholder}")
        places = [solve._plain(p) for p in solve._places_listed(label)]
        if not places or not city:
            return False
        if (
            city not in places
            and any(solve._NYC_PLACE_RE.search(p) for p in places)
            and solve._state_code(_text(answers, "address_state")) in (None, "ny")
        ):
            return False  # a borough is New York too
        return _same_yes_no(key, value, "yes" if city in places else "no")
    if key == "currently_in_nyc":
        state = solve._state_code(_text(answers, "address_state"))
        outside = bool(city) and state not in (None, "ny") and not solve._NYC_PLACE_RE.search(city)
        return outside and _same_yes_no(key, value, "no")
    if key == "state_resident":
        found = solve._STATE_RESIDENT_RE.match(text)
        asked = solve._state_code(found.group("state")) if found else None
        mine = solve._state_code(_text(answers, "address_state"))
        if asked is None or mine is None:
            return False
        return _same_yes_no(key, value, "yes" if asked == mine else "no")
    if key == "sponsorship_type":
        return _text(answers, "sponsorship").casefold() == "no" and bool(
            solve._NO_SPONSORSHIP_OPTION_RE.search(solve._plain(value))
        )
    return False


def _derived_from_standing(key: str, value: str, res: Resolution, standing: Any) -> bool:
    if key == "startup_experience":
        return standing.founder_experience is True and _same_yes_no(key, value, "yes")
    if key == "start_availability" and standing.earliest_start:
        text = solve._clean_text(f"{res.field.label} {res.field.placeholder}")
        asked = solve._START_BY_RE.search(text)
        found = solve._month_year(text[asked.end():]) if asked else None
        if found is None:
            return False
        start = standing.earliest_start
        return _same_yes_no(key, value, "yes" if found >= (start.year, start.month) else "no")
    if key == "pronouns":
        matcher = solve._pronouns_option_re(standing.pronouns)
        return bool(matcher and matcher.fullmatch(solve._plain(value)))
    if key == "school":
        matcher = solve._school_option_re()
        return bool(matcher and value in res.field.options and matcher.search(solve._plain(value)))
    return False


def _claim(key: str, value: str, res: Resolution, answers: dict[str, str], standing: Any) -> str:
    """The source whose meaning `value` carries for `key`, or ""."""
    stored = _text(answers, key)
    if key == "preferred_name" and not stored:
        stored = _text(answers, "first_name")
    if stored and _says(key, value, stored, res):
        return "stored"
    if any(_says(key, value, t, res) for t in _standing_texts(key, standing)):
        return "standing"
    # A stored answer that says something else is never overruled by a derivation, except
    # where the derivation reads that same answer (a degree line, a name).
    if stored and key not in _NAME_KEYS | {"degree", "field_of_study", "gpa"}:
        return ""
    if _derived(key, value, res, answers):
        return "derived"
    return "standing" if _derived_from_standing(key, value, res, standing) else ""


def _rule_holds(res: Resolution, key: str, value: str, claim: Callable[[str], bool],
                answers: dict[str, str], standing: Any) -> bool:
    """A react-select's option is picked by fill.py from `option_rule` and `option_args`, so
    those must say what the student said too, not only `value`. "affirm" and "acknowledge"
    can pick an "I agree" the student never gave, and so can an unknown rule: refused."""
    rule, args = res.option_rule, res.option_args
    if rule == "yes_no":
        return args[:1] == [value] and _norm(value) in ("yes", "no")
    if rule == "yes_no_statement":
        return args == [value, key] and _norm(value) in ("yes", "no")
    if rule == "first_unique_equal":
        if key.startswith("education_"):
            return False
        return bool(args) and all(claim(a) for a in args)
    if rule == "starts_with":
        return key == "degree" and args == ["Bachelor"] and claim("Bachelor's")
    if rule == "in_progress":
        degree = _text(answers, "degree")
        return key == "degree" and solve._graduated(degree, date.today()) is False
    if rule == "country":
        country = _text(answers, "country")
        return bool(country) and args == [country] and solve.same_place(country, value)
    if rule == "school":
        return key == "school" and value == standing.school
    if rule == "pronouns":
        return key == "pronouns" and value == standing.pronouns
    if rule in ("company_site", "company_site_or_other"):
        stored = _text(answers, "how_heard")
        return key == "how_heard" and args[:1] == [stored] and names_company_site(
            stored, args[1] if len(args) > 1 else None
        )
    return False


def _check_source(res: Resolution, key: str, answers: dict[str, str], standing: Any) -> str:
    """A box is ticked only when a stored value says exactly what the box says: the student's
    pronouns, or their stored Yes to relocating. Nothing else, and never a consent."""
    own = solve._plain(res.field.label.partition(CHECKBOX_TITLE_SEP)[0])
    if key == "pronouns":
        matcher = solve._pronouns_option_re(standing.pronouns)
        return "standing" if matcher and matcher.fullmatch(own) else ""
    if key == "willing_to_relocate":
        says_so = (
            solve._RELOCATE_WORD_RE.search(own)
            and not _NOT_WILLING_RE.search(own)
            and not _CONSENT_LABEL_RE.search(solve._plain(res.field.label))
        )
        return "stored" if says_so and _text(answers, key).casefold() == "yes" else ""
    return ""


def own_resume_path() -> Path:
    """The student's own resume file: [resume] base_pdf."""
    from jobhunt import eligibility

    return Path(eligibility.user_preferences().resume.base_pdf).expanduser()


def _is_own_resume(path: str) -> bool:
    """Whether the file is the student's own resume ([resume] base_pdf), byte for byte. A
    rewritten (AI-tailored) PDF is not, whatever it is called."""
    try:
        return Path(path).read_bytes() == own_resume_path().read_bytes()
    except Exception:  # noqa: BLE001 - a file that cannot be compared is not trusted
        return False


_EDU_DATE_KEY_RE = re.compile(r"education_(start|end)_(month|year)")


def _recomputed(res: Resolution, key: str, answers: dict[str, str], standing: Any) -> bool:
    """Whether `res` is exactly what the education, GPA, timing and citizenship rules derive
    from the stored facts: the rule is run again here on the student's own values, and the
    value, the menu rule and its arguments must all equal its output. A value the rule would
    not produce for these facts (a GPA rounded up, a date the student never stored) is not
    one of them, so it parks."""
    field = res.field
    text = solve._clean_text(f"{field.label} {field.placeholder}")
    wanted: list[Resolution | None] = []
    edu = _EDU_DATE_KEY_RE.fullmatch(key)
    if edu:
        wanted.append(solve._education_date_answer(field, edu.group(1), edu.group(2), answers))
    if key in ("graduation_date", "degree_completed"):
        wanted.append(solve._education_level_answer(field, text, answers))
    if key in ("gpa", "graduation_date"):
        wanted.append(solve._gpa_level_answer(field, key, answers))
    if key == "gpa":
        wanted.append(solve._gpa_answer(field, key, answers, None, None))
        degree_gpa = solve._gpa_from_degree(_text(answers, "degree"))
        if degree_gpa is not None and not _text(answers, "gpa"):
            wanted.append(solve._derived_gpa_answer(field, key, degree_gpa, answers))
    if key == "how_heard":
        company = res.option_args[1] if len(res.option_args) > 1 else None
        wanted.append(solve.how_heard_synonym_answer(field, key, answers, company))
    if key == "degree":
        wanted.append(solve._degree_answer(field, key, answers, None, None))
    if key == "citizenship":
        wanted.append(citizenship.answer(field, answers))
    if key == "seeking_term":
        wanted.append(solve._seeking_term_answer(field, text))
    if key in DEMOGRAPHIC_KEYS:
        wanted.append(self_id.answer(field, key, answers))
    if key == "start_date" and standing.earliest_start and solve._INTERNSHIP_START_RE.search(text):
        latest = standing.latest_end.isoformat() if standing.latest_end else ""
        wanted.append(
            solve._picked(
                field, key, standing.earliest_start_text, "internship_start",
                [standing.earliest_start.isoformat(), latest],
            )
        )
    return any(
        w is not None
        and w.action == "fill"
        and (w.value, w.option_rule, list(w.option_args))
        == (res.value, res.option_rule, list(res.option_args))
        for w in wanted
    )


# Questions auto-send never answers from a rule. One word ("not", "other than", a note under
# the question) flips what a Yes means, and a wrong Yes is a false legal statement. A GPA
# "in your major" is a different number from the overall GPA setup stores. Only an answer the
# student saved for this exact question counts.
_ATTESTATION_RE = questions.LEGAL_WORDING_RE
# A question that says what its own Yes or No means ("Select No if you require sponsorship")
# can turn a true stored answer into a false one.
_INSTRUCTED_RE = re.compile(
    r"\b(?:select|answer|choose|mark|check|enter|respond|pick|say|indicate|put|click|type|write|"
    r"tick|reply|input|fill\s+in)\s+(?:(?:with|the|a|an|option|only)\s+){0,3}"
    r"[\"'\u201c\u2018]?(?:yes|no)\b|\b(?:yes|no)[\"'\u201d\u2019]?\s*(?:=|means\b)",
    re.I,
)
# Sponsorship and the right to work are the two answers a wrong Yes or No hurts most, and a
# list of tricky wordings never ends ("in Canada?", "without sponsorship?", "do you know
# anyone who..."). So auto-send answers them only when the WHOLE question is one of the
# standard wordings below and every choice is a bare Yes or No. Anything else waits for the
# student.
_US = r"(?: in (?:the )?(?:u\.? ?s\.?(?: ?a\.?)?|united states(?: of america)?))"
_WHEN = (
    r"(?:,? (?:now|currently|presently)(?:,? (?:or|and|and/or)(?: will you)?"
    r"(?: at (?:any|some) (?:time|point))? in (?:the )?future)?,?"
    r"|,? (?:at (?:any|some) (?:time|point) )?in the future,?)"
)
_VISA_EXAMPLES = (
    r"(?: \((?:e\.? ?g\.?,?|i\.e\.,?|such as|for example,?)"
    r"(?:[ ,/]|\b(?:an?|h-?1b|tn|o-?1|e-?3|f-?1|opt|stem|visa|status|transfer|or|etc\.?))+\))"
)
_LEGAL_ASKS = {
    "sponsorship": re.compile(
        rf"(?:will|do|would) you{_WHEN}? (?:require|need)"
        rf"(?: (?:visa|employment|immigration|employer|work))?(?: visa)? sponsorship{_WHEN}?"
        r"(?: for (?:an? )?(?:employment|work) (?:visa|authori[sz]ation)(?: status)?)?"
        rf"{_VISA_EXAMPLES}?"
        rf"(?: (?:in order )?to (?:(?:legally|lawfully) )?(?:work|continue working)(?: (?:legally|lawfully))?)?"
        rf"{_US}?{_WHEN}?{_VISA_EXAMPLES}? ?\??",
        re.I,
    ),
    "work_authorization": re.compile(
        r"(?:are you(?: (?:currently|presently))?(?: (?:legally|lawfully))?(?: (?:currently|presently))?"
        r" (?:authori[sz]ed|eligible|permitted) to(?: (?:legally|lawfully))? work(?: (?:legally|lawfully))?"
        r"|are you(?: currently)? (?:legally|lawfully) able to work"
        r"|do you(?: currently)? have (?:the )?(?:legal )?(?:right|authori[sz]ation) to work)"
        rf"{_US}? ?\??",
        re.I,
    ),
    "willing_to_relocate": re.compile(
        r"(?:(?:are you|would you be)(?: (?:currently|also))? (?:willing|open|able|prepared) to|(?:i am )?(?:willing|open) to)"
        r" relocat(?:e|ing|ion)(?: (?:for|to) (?:this|the) (?:role|position|job|internship|opportunity|location)"
        r"| to (?:a|one of the) (?:city|cities|locations?)(?: (?:on|listed in|in) the job (?:description|posting))?)? ?\??",
        re.I,
    ),
    # No days a week and no "full-time": the student was only asked whether they are open
    # to working in an office, not how often.
    "onsite_ok": re.compile(
        r"(?:are you|would you be)(?: (?:willing|open|able|comfortable|available))?(?: and (?:willing|able))?"
        r"(?: to)?(?: (?:work|working|commute and work))"
        r"(?: (?:on[- ]?site|in[- ](?:the[- ])?(?:office|person)|(?:from|in|at) (?:our|the) office)) ?\??",
        re.I,
    ),
    "over_18": re.compile(
        r"are you(?: (?:at least|over|older than))?(?: the age of)? (?:18|eighteen)"
        r"(?: years?)?(?: (?:of age|old))?(?: or (?:older|over|above))? ?\??",
        re.I,
    ),
}
_BARE_CHOICE_RE = re.compile(
    r"\W*(?:yes|no)?\W*|\W*(?:please\s+)?(?:select|choose)(?:\s+(?:one|an?\s+option|an?\s+answer))?\W*",
    re.I,
)
# For any other stored yes or no ("are you unable to relocate?", "are you under 18?").
_NEGATED_RE = re.compile(
    r"\b(?:not|without|never|unable|unwilling|cannot|neither|nor)\b|n['\u2019]t\b|"
    r"\b(?:under|younger\s+than|below)\s+(?:the\s+age\s+of\s+)?(?:18|eighteen)\b",
    re.I,
)
_MAJOR_GPA_RE = re.compile(r"\bmajor\b.*\bgpa\b|\bgpa\b.*\bmajor\b", re.I | re.S)


def _plain_legal_question(res: Resolution, key: str) -> bool:
    """Whether a yes-or-no field asks a standard question, with bare Yes and No choices.
    A checkbox in a group carries its own choice after the separator."""
    # A box in a group is labelled with its own words first, then the group's title.
    own, grouped, title = res.field.label.partition(CHECKBOX_TITLE_SEP)
    question = own
    if res.action == "check":
        if grouped and _BARE_CHOICE_RE.fullmatch(own):
            if own.strip(" .").lower() != "yes":
                return False
            question = title
        # A box whose own words are the statement ("Open to relocating"), under a title
        # that does not turn it around. Never for sponsorship or the right to work.
        elif key in ("sponsorship", "work_authorization") or _NEGATED_RE.search(title):
            return False
    question = " ".join(question.split())
    question = re.sub(r"(?: ?(?:\*|✱|\(required\)))+$", "", question, flags=re.I)
    if not _LEGAL_ASKS[key].fullmatch(question):
        return False
    if res.action == "check":
        return True
    return all(_BARE_CHOICE_RE.fullmatch(text) for text in (res.field.placeholder, *res.field.options))


# School, degree and GPA are about the student's own current studies. A label may only use
# these words: one more ("high", "graduate", "master's", "parents") asks about something else.
_FILLER = "a an the your you is are was what which please select enter provide indicate list name of or and do did have if applicable current currently most recent education required optional"
_PLAIN_WORDS = {
    key: frozenset(f"{_FILLER} {words}".split())
    for key, words in {
        "school": "school university college institution attended attend attending undergraduate undergrad",
        "degree": "degree type level highest completed earned obtained pursuing studying toward towards for expected undergraduate undergrad",
        "gpa": "gpa cumulative overall grade point average out on in scale 4 0 00 undergraduate undergrad college university",
    }.items()
}


def _needs_the_student(res: Resolution, key: str) -> bool:
    """Whether this field is one only the student may answer: a citizenship or export-control
    question (by its wording or its choices), one that redefines Yes and No, or a major GPA."""
    if key.startswith("custom:"):
        return False
    text = f"{res.field.label} {res.field.placeholder}"
    if key == citizenship.KEY or _INSTRUCTED_RE.search(text):
        return True
    if _ATTESTATION_RE.search(" ".join([text, *res.field.options])):
        return True
    if key in _LEGAL_ASKS:
        if not _plain_legal_question(res, key):
            return True
    elif key not in DEMOGRAPHIC_KEYS and key not in CONSENT_KEYS and res.action == "fill":
        if re.match(r"\W*(?:yes|no)\b(?!')", str(res.value or ""), re.I):
            return True
    # "Not Applicable" to a master's GPA is true for a bachelor's student, so that rule keeps its own check.
    not_applicable = str(res.value or "").strip().lower() == "not applicable"
    if key in _PLAIN_WORDS and not not_applicable:
        if not set(re.findall(r"[a-z0-9]+", res.field.label.lower())) <= _PLAIN_WORDS[key]:
            return True
    return "gpa" in f"{key} {text}".lower() and bool(_MAJOR_GPA_RE.search(text))


def cover_letter_source(res: Resolution, cover: cover_template.Context | None) -> str:
    """"cover_letter_template" when `res` uploads exactly the letter the student's own
    template renders for this posting into a cover-letter file field; "" otherwise."""
    return cover_template.source_for(res, cover)


def source_permitted(source: str, field_kind: str, semantic_key: str | None) -> bool:
    """Whether a value with this source may be sent. The cover-letter source stands only for a
    cover-letter FILE field; every other source is judged by ALLOWED_SOURCES alone."""
    if source == cover_template.SOURCE:
        return field_kind == "file" and semantic_key == "cover_letter"
    return source in ALLOWED_SOURCES


def source_of(
    res: Resolution,
    answers: dict[str, str],
    resume_path: str | None,
    cover: cover_template.Context | None = None,
) -> str:
    """The source behind one resolution, or "" when nothing allowed stands behind it."""
    if res.draft:
        return "draft"
    key = res.semantic_key or ""
    if res.action == "upload" and key == "cover_letter":
        return cover_letter_source(res, cover)
    if res.action == "upload":
        if key != "resume" or not resume_path or res.value != resume_path:
            return ""
        return "resume" if _is_own_resume(resume_path) else ""
    if res.action not in ("fill", "check") or not key:
        return ""
    # The student's own answer for this one posting stands or falls on job_source alone: it is
    # the only way a legal question is ever sent, and the rule checks below (which refuse a
    # citizenship wording or a Yes or No for any key a rule did not give) do not apply to it.
    if key.startswith(questions.JOB_PREFIX):
        value = str(res.value or "").strip()
        return job_source(res, key, value, answers) if res.action == "fill" and value else ""
    if _needs_the_student(res, key):
        return ""
    student = getattr(answers, "student", answers)
    standing = _standing()
    if res.action == "check":
        return _check_source(res, key, student, standing)
    value = str(res.value or "").strip()
    if not value:
        return ""
    if key in DEMOGRAPHIC_KEYS:
        if res.option_rule == "decline" or (not res.option_rule and _is_decline(value)):
            return "eeo_decline"
        # A real answer stands only when the rule, run again on the student's own stored
        # choice, gives this very option (or this very menu rule and arguments).
        return "derived" if _recomputed(res, key, student, standing) else ""
    if key in CONSENT_KEYS:
        stored = _text(student, key)
        same = stored and _norm(value) == _norm(stored)
        return "stored" if same and not res.option_rule else ""
    label = solve._plain(res.field.label)
    if _CONSENT_LABEL_RE.search(label) and _AFFIRMATIVE_RE.match(solve._plain(value)):
        return ""
    if key in _NAME_KEYS and solve._SIGNATURE_LABEL_RE.search(label):
        return ""
    if res.fallback_value and not solve.same_place(_text(student, "country"), res.fallback_value):
        return ""

    if _recomputed(res, key, student, standing):
        return "derived"

    def claim(candidate: str) -> str:
        return _claim(key, candidate, res, student, standing)

    if res.option_rule:
        if not _rule_holds(res, key, value, lambda c: bool(claim(c)), student, standing):
            return ""
        if res.option_rule in ("starts_with", "in_progress"):
            return "derived"
    return claim(value)


def _is_decline(value: str) -> bool:
    return bool(solve._DECLINE_OPTION_RE.search(solve._plain(value)))


def annotate(
    resolutions: list[Resolution],
    answers: dict[str, str],
    resume_path: str | None,
    cover: cover_template.Context | None = None,
) -> list[Resolution]:
    """The same resolutions, each carrying its source."""
    return [replace(res, source=source_of(res, answers, resume_path, cover)) for res in resolutions]


def park_unsourced(resolutions: list[Resolution]) -> list[Resolution]:
    """Click mode: whatever the gate would refuse is not typed or ticked at all. It becomes a
    question left on the form, so a required one parks the application for the student."""
    parked: list[Resolution] = []
    for res in resolutions:
        key = res.semantic_key or ""
        if (
            res.action in ("fill", "upload", "check")
            and not res.draft
            and not source_permitted(res.source, res.field.kind, res.semantic_key)
        ):
            res = replace(
                res,
                action="ask",
                value=None,
                option_rule="",
                option_args=[],
                fallback_value=None,
                # The first wording is what the questions list offers to store an answer for.
                reason=f"no stored answer for '{key}'"
                if key in questions.WORDING
                else "no answer from you stands behind it",
            )
        parked.append(res)
    return parked
