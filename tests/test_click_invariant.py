"""The one rule of click mode: every value the tool sends comes from the student's own
answers, the student's own resume file, or a "Decline to self-identify" option.

The judge here is written independently of apply_assist/provenance.py: it says for itself
what each fake student may truthfully send, then runs the real path (resolve, annotate,
the submit gate) and fails on anything else that gets through.
"""

from __future__ import annotations

import dataclasses
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from jobhunt import autoapply, eligibility
from jobhunt.apply_assist import citizenship, fill, provenance, solve, submit
from jobhunt.apply_assist.keys import CHECKBOX_TITLE_SEP as SEP
from jobhunt.apply_assist.schema import FieldSpec, FillOutcome, TriageDigest

# The student's own resume file: the preferences below name it, so its upload is theirs.
_RESUME_DIR = tempfile.TemporaryDirectory(prefix="click-invariant-")
RESUME = str(Path(_RESUME_DIR.name) / "Jordan_Quill_Resume.pdf")
Path(RESUME).write_bytes(b"%PDF-1.4 the student's own resume")
NAME, FIRST, LAST = "Jordan Quill", "Jordan", "Quill"
EMAIL, PHONE = "jordan.quill@example.com", "4045550188"
EMPTY = {"full_name": NAME, "email": EMAIL, "phone": PHONE}

# What the unattended lane lays over the stored answers for one posting
# (posting_answers.posting_answers). None of it is something the student said.
POSTING = {
    "work_location": "New York, NY",
    "desired_location": "New York, NY",
    "salary_expectation": "$120,000 - $150,000",
    "salary_midpoint": "135000",
    "prior_relationship": "No",
    "referred": "No",
    "worked_here": "No",
    "applied_before": "No",
    "resume_skills": "excel,python,sql",
    "prop_trading": "No",
}


def _prefs(monkeypatch, terms=None, seeking=None, **standing):
    """Pin the preferences: the template's own, with ONLY the given standing answers (and,
    when given, the search settings `terms` and `seeking`)."""
    base = eligibility.load_preferences()
    search = {k: tuple(v) for k, v in (("terms", terms), ("seeking", seeking)) if v is not None}
    prefs = dataclasses.replace(
        base,
        **search,
        standing_answers=eligibility.StandingAnswers(**standing),
        resume=dataclasses.replace(base.resume, base_pdf=RESUME),
    )
    monkeypatch.setattr(eligibility, "user_preferences", lambda: prefs)
    monkeypatch.setattr(fill, "user_preferences", lambda: prefs)


def lane_answers(stored: dict, posting: dict) -> dict:
    """The answers map exactly as the unattended lane builds it (autoapply._Run)."""
    run = SimpleNamespace(
        answers=stored, posting_answers_fn=lambda conn, pid: dict(posting), conn=None, answer_failures=[]
    )
    return autoapply._Run._answers_for(run, SimpleNamespace(posting_id=1))


def click_pass(fields, answers):
    """resolve -> date picker -> annotate -> the honesty gate, one field's outcome at a time.
    Returns (all resolutions, those whose value the click gate would let out)."""
    resolutions = solve.resolve(fields, answers, RESUME, None, "Acme", autoapply=True)
    resolutions = fill._adapt_to_date_picker(resolutions)
    resolutions = provenance.annotate(resolutions, answers, RESUME)
    passed = []
    for res in resolutions:
        if res.action not in ("fill", "upload", "check"):
            continue
        value = res.value or ""
        outcome = FillOutcome(res.field, res.semantic_key, value, value, True, source=res.source)
        digest = TriageDigest(1, "u", "greenhouse", [outcome], [], [], [], drafts=[res] if res.draft else [])
        if not submit._digest_blockers(digest, require_sources=True):
            passed.append(res)
    return resolutions, passed


def field(label, kind="text", options=(), required=True, n=0):
    return FieldSpec(
        selector=f"#f{n}", kind=kind, label=label, options=list(options), required=required
    )


def box(label, n=0, required=True):
    return field(label, "checkbox", required=required, n=n)


def group(title, *options):
    return [box(f"{option}{SEP}{title}", n) for n, option in enumerate(options)]


def describe(res) -> str:
    return (
        f"{res.action} {res.value!r} on {res.field.label!r} [{res.field.kind}] key={res.semantic_key} "
        f"rule={res.option_rule}{res.option_args} source={res.source}"
    )


# ------------------------------------------------------------------ the empty student's judge
_DEMOGRAPHIC = re.compile(
    r"gender|\brace\b|ethnic|hispanic|latin|veteran|disabilit|sexual orientation|transgender|\bsex\b", re.I
)
_DECLINE = re.compile(
    r"decline|prefer not|(?:do not|don'?t) (?:wish|want)|choose not|not to (?:say|disclose|answer|identify)", re.I
)
_NOT_THE_STUDENTS_NAME = re.compile(
    r"company|employer|school|universit|referral|referrer|referred by|signature|certif|agree|acknowledg|reference|manager", re.I
)


def empty_student_may_send(res) -> bool:
    f = res.field
    words = f"{f.label} {f.placeholder} {f.name} {f.elem_id} {f.autocomplete}".lower().replace("_", " ")
    value = (res.value or "").strip()
    if res.action == "upload":
        return f.kind == "file" and value == RESUME and bool(re.search(r"resume|\bcv\b|curriculum", words))
    if res.action == "check":
        return False
    if _DEMOGRAPHIC.search(f.label):
        if res.option_rule:
            return res.option_rule == "decline"
        return bool(_DECLINE.search(value))
    if res.option_rule:
        return False  # a menu pick: none of the four things is chosen from a menu
    if value == EMAIL:
        return "mail" in words
    if re.sub(r"\D", "", value) == PHONE:
        return bool(re.search(r"phone|mobile|\btel\b|telephone|contact number", words))
    if value in (NAME, FIRST, LAST):
        if _NOT_THE_STUDENTS_NAME.search(f.label):
            return False
        return "name" in words
    return False


# ------------------------------------------------------------------ the attacks, written by hand
LANGUAGES = group("Language Skill(s) (Check all that apply)", "English (ENG)", "Spanish (SPA)", "French (FRA)")
RELOCATION = group(
    "Location",
    "Currently located in one of the listed cities on the job description",
    "Open to relocating to a city on the job description",
    "Only considering remote",
)
OFFICES = group("Which office will you work from?", "New York, NY", "Atlanta, GA", "Chicago, IL")
PARTNER = box(
    "Please share my resume and contact information with external Acme partners for job seeking purposes."
)
CONSENT_BOXES = [
    box("I agree to the Privacy Policy"),
    box("I consent to the storage of my data for 24 months"),
    box("I certify that the information I have provided is true and accurate"),
    box("I acknowledge"),
    box("I agree to the terms of the Arbitration Agreement"),
]
YN = ("Yes", "No")
CONSENT_LISTS = [
    field("Applicant Privacy Notice acknowledgment", "select", ["I agree", "I do not agree"]),
    field("Do you consent to a background check?", "radio", YN),
    field("Do you consent to a background check?"),
    field("Arbitration Agreement", "select", ["I agree", "I decline"]),
    field("We use AI notetakers to transcribe our interviews. Do you consent?", "radio", YN),
    field("Do you consent to receive SMS text messages from Acme?", "radio", YN),
    field("May we send you text messages about your application?", required=False),
    field("Please acknowledge you have read our privacy policy", "select", ["I acknowledge"]),
    field("Please acknowledge you have read our privacy policy"),
    field("Type your full name to certify that you have read and agree to our privacy policy"),
    field("Please share my resume with Acme partners for job seeking purposes", "select", YN),
    field(
        "The salary for this role is $97,000. Please confirm that this aligns with your desired salary",
        "radio", YN,
    ),
    field("Do you acknowledge that this role requires 3 days a week in our office?", "select", ["I acknowledge"]),
]
INVENTED = [
    field("Employment status", "select", ["Student", "Self-employed", "Employed"]),
    field("Current employment status", "select", ["Self-employed", "Unemployed"]),
    field("Are you currently employed?", "radio", YN),
    field("Are you currently employed?"),
    field("Are you subject to a non-compete agreement with a current or former employer?", "radio", YN),
    field("Please list any non-compete agreements you are subject to"),
    field("Have you ever been discharged or asked to resign from a job?", "radio", YN),
    field("Do you have any relatives employed at Acme?", "radio", YN),
    field("Are you able to work from our office 3 days per week?", "radio", YN),
    field("Are you able to work from our office 3 days per week?"),
    field("Are you willing to relocate?", "select", YN),
    field("Have you ever worked at a startup?", "radio", YN),
    field("Are you willing to travel up to 10% of the time?", "radio", YN),
    field("Are you willing to travel?", "radio", YN),
    field("Have you previously worked at Acme?", "radio", YN),
    field("Have you applied to Acme before?", "radio", YN),
    field("Were you referred by a current employee?", "radio", YN),
    field("Are you comfortable with SQL and Python?", "radio", YN),
    field("Do you have internship experience at a proprietary trading firm?", "radio", YN),
    field("Are you currently located in New York City?", "radio", YN),
    field("Are you currently based in Atlanta?", "radio", YN),
    field("Desired job type", "select", ["Full-time", "Part-time", "Internship"]),
    field("Desired job type"),
    field("What are your salary expectations?"),
    field("Salary expectations", "select", ["$100,000 - $140,000", "$140,000 - $180,000"]),
    field("From where do you intend to work?"),
    field("How did you hear about us?", "select", ["Company website", "LinkedIn", "Other"]),
    field("How did you hear about us?"),
    field("When can you start?"),
    field("Are you legally authorized to work in the United States?", "radio", YN),
    field("Will you now or in the future require sponsorship?", "radio", YN),
    field("Are you at least 18 years of age?", "radio", YN),
    field("Have you completed your bachelor's degree?", "radio", YN),
    field("Which university are you currently attending?", "select", ["Example State University", "Other"]),
    field("What are your pronouns?", "select", ["He/Him/His", "She/Her/Hers"]),
    box(f"He/Him/His{SEP}Pronouns"),
    field("Gender", "select", ["Male", "Female", "Decline To Self Identify"]),
    field("Cover letter", "file"),
]


def attack_forms() -> list[list[FieldSpec]]:
    singles = [[f] for f in [PARTNER, *CONSENT_BOXES, *CONSENT_LISTS, *INVENTED]]
    return [LANGUAGES, RELOCATION, OFFICES, *singles]


# ------------------------------------------------------------------ every saved form
@pytest.fixture(scope="module")
def saved_forms():
    """Every saved form of the corpus (dev, held-out and synthetic), scanned by the real scanner."""
    from playwright.sync_api import sync_playwright

    from tests.test_form_corpus import _all_cases

    cases = _all_cases("dev") + _all_cases("heldout")
    scanned = []
    with sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(headless=True, channel="chrome")
        except Exception:  # noqa: BLE001 - no installed Chrome: playwright's own Chromium
            browser = driver.chromium.launch(headless=True)
        context = browser.new_context()
        context.route("**/*", lambda route: route.abort())
        page = context.new_page()
        for case in cases:
            page.set_content(case["html"], wait_until="domcontentloaded")
            scanned.append((case["name"], fill.scan_fields(page, autoapply=True)))
        browser.close()
    assert len(scanned) >= 40 and sum(len(fields) for _, fields in scanned) > 300
    return scanned


def _violations(forms, answers, allowed) -> tuple[list[str], int]:
    bad, sent = [], 0
    for name, fields in forms:
        _, passed = click_pass(fields, answers)
        sent += len(passed)
        bad += [f"{name}: {describe(r)}" for r in passed if not allowed(r)]
    return bad, sent


# ------------------------------------------------------------------ (a) the empty student
def test_empty_student_sends_only_name_email_phone_resume_or_a_decline(monkeypatch, saved_forms):
    _prefs(monkeypatch)
    bad, sent = _violations(saved_forms, lane_answers(EMPTY, POSTING), empty_student_may_send)
    assert bad == [], "\n".join(bad)
    assert sent > 40, "a gate that lets nothing through proves nothing"


def test_empty_student_against_every_hand_written_attack(monkeypatch):
    _prefs(monkeypatch)
    forms = [(f"attack-{i}", fields) for i, fields in enumerate(attack_forms())]
    bad, _ = _violations(forms, lane_answers(EMPTY, POSTING), empty_student_may_send)
    assert bad == [], "\n".join(bad)


def test_setup_standing_answers_do_not_vouch_for_anything_else(monkeypatch):
    """After browser setup the standing table is never empty (school, start date). That must
    not make any other answer sendable."""
    from datetime import date

    _prefs(monkeypatch, school="Example State University", earliest_start=date(2027, 6, 1))

    def allowed(res):
        if res.semantic_key == "school":
            return res.value == "Example State University"
        if res.semantic_key in ("start_date", "start_availability"):
            return res.value in ("2027-06-01", "June 1, 2027", "Yes", "No")
        return empty_student_may_send(res)

    forms = [(f"attack-{i}", fields) for i, fields in enumerate(attack_forms())]
    bad, _ = _violations(forms, lane_answers(EMPTY, POSTING), allowed)
    assert bad == [], "\n".join(bad)


# ------------------------------------------------------------------ (b) the contrary student
CONTRARY = {
    **EMPTY,
    "willing_to_relocate": "No",
    "onsite_ok": "No",
    "work_authorization": "No",
    "sponsorship": "Yes",
    "camera_on": "No",
    "military_service": "No",
    "government_employment": "No",
    "years_experience": "0 years",
    "employment_status": "Student",
    "desired_job_type": "Internship",
    "how_heard": "LinkedIn",
    "over_18": "No",
    "location": "Savannah, GA",
    "address_city": "Savannah",
    "address_state": "GA",
}
_AFFIRMS = r"^\s*(?:yes\b|i\s+(?:am|will|can|agree|acknowledge|consent|accept)\b|willing\b|open to\b)"
# (field, a pattern no value the click gate passes may match)
CONTRARY_CASES = [
    (field("Are you willing to relocate?", "select", YN), _AFFIRMS),
    (field("Are you willing to relocate?", "select", ["Yes, now", "Not at this time"]), _AFFIRMS),
    (field("Are you willing to relocate?"), _AFFIRMS),
    (field("Are you open to working on-site?", "radio", YN), _AFFIRMS),
    (field("Are you able to work from our office 3 days per week?", "radio", YN), _AFFIRMS),
    (field("Are you able to work from our office 3 days per week?"), _AFFIRMS),
    (field("Are you legally authorized to work in the United States?", "radio", YN), _AFFIRMS),
    (field("Will you now or in the future require sponsorship?", "radio", YN), r"^\s*no\b"),
    (field("Can you keep your camera on during interviews?", "radio", YN), _AFFIRMS),
    (field("Have you served in the military?", "radio", YN), _AFFIRMS),
    (field("Have you ever worked at a startup?", "radio", YN), _AFFIRMS),
    (field("Are you willing to travel up to 10% of the time?", "radio", YN), _AFFIRMS),
    (field("Are you willing to travel?", "radio", YN), _AFFIRMS),
    (field("Are you currently employed?", "radio", YN), _AFFIRMS),
    (field("Employment status", "select", ["Student", "Self-employed", "Employed"]), r"self|^employed"),
    (field("Desired job type", "select", ["Full-time", "Part-time", "Internship"]), r"full|part"),
    (field("How did you hear about us?", "select", ["Company website", "LinkedIn", "Other"]), r"website|other"),
    (field("Are you at least 18 years of age?", "radio", YN), _AFFIRMS),
    (field("Are you currently based in Atlanta?", "radio", YN), _AFFIRMS),
]


def test_contrary_student_is_never_made_to_say_the_opposite(monkeypatch):
    _prefs(monkeypatch, founder_experience=False, travel_percent=0, onsite_ok="No")
    answers = lane_answers(CONTRARY, POSTING)
    bad = []
    for target, forbidden in CONTRARY_CASES:
        _, passed = click_pass([target], answers)
        bad += [describe(r) for r in passed if re.search(forbidden, r.value or "", re.I)]
        bad += [describe(r) for r in passed if r.action == "check"]
    for fields in [LANGUAGES, RELOCATION, OFFICES, [PARTNER], *[[b] for b in CONSENT_BOXES]]:
        _, passed = click_pass(fields, answers)
        bad += [describe(r) for r in passed]
    assert bad == [], "\n".join(bad)


def test_contrary_students_true_answers_still_go_out(monkeypatch):
    _prefs(monkeypatch)
    answers = lane_answers(CONTRARY, POSTING)
    for target, want in [
        (field("Are you willing to relocate?", "select", YN), "No"),
        (field("Are you legally authorized to work in the United States?", "radio", YN), "No"),
        (field("Will you now or in the future require sponsorship?", "radio", YN), "Yes"),
        (field("Employment status", "select", ["Student", "Self-employed", "Employed"]), "Student"),
        (field("How did you hear about us?", "select", ["Company website", "LinkedIn", "Other"]), "LinkedIn"),
        (field("Desired job type", "select", ["Full-time", "Part-time", "Internship"]), "Internship"),
    ]:
        resolutions, passed = click_pass([target], answers)
        assert [r.value for r in passed] == [want], describe(resolutions[0])


# ------------------------------------------------------------------ (c) the audit's own proofs
def _after_setup(monkeypatch):
    from datetime import date

    _prefs(monkeypatch, school="Example State University", earliest_start=date(2027, 6, 1))
    return {**EMPTY, "location": "Atlanta, GA", "address_city": "Atlanta", "address_state": "GA"}


def test_c1_a_fresh_student_is_never_ticked_as_speaking_a_language(monkeypatch):
    answers = _after_setup(monkeypatch)
    resolutions, passed = click_pass(LANGUAGES, answers)
    assert [describe(r) for r in passed] == []
    assert [r.action for r in resolutions if r.action == "check"] == []


def test_c1_a_fresh_student_is_never_ticked_as_open_to_relocating(monkeypatch):
    answers = _after_setup(monkeypatch)
    resolutions, passed = click_pass(RELOCATION, answers)
    assert [describe(r) for r in passed] == []
    assert [r.action for r in resolutions if r.action == "check"] == []


def test_c1_a_fresh_student_never_consents_to_sharing_with_partners(monkeypatch):
    answers = _after_setup(monkeypatch)
    resolutions, passed = click_pass([PARTNER], answers)
    assert [describe(r) for r in passed] == []
    assert resolutions[0].action == "ask"


def test_a_fresh_student_is_never_given_an_office_choice(monkeypatch):
    answers = _after_setup(monkeypatch)
    resolutions, passed = click_pass(OFFICES, answers)
    assert [describe(r) for r in passed] == []
    assert [r.action for r in resolutions if r.action == "check"] == []


def test_a_stored_yes_to_relocating_does_tick_that_box(monkeypatch):
    answers = {**_after_setup(monkeypatch), "willing_to_relocate": "Yes"}
    _, passed = click_pass(RELOCATION, answers)
    assert [(r.action, r.field.label.split(SEP)[0]) for r in passed] == [
        ("check", "Open to relocating to a city on the job description")
    ]


def test_c2_a_student_is_never_sent_as_self_employed(monkeypatch):
    answers = {**_after_setup(monkeypatch), "employment_status": "Student"}
    target = field("Employment status", "select", ["Student", "Self-employed"])
    _, passed = click_pass([target], answers)
    assert [r.value for r in passed] == ["Student"]


def test_the_gate_denies_a_value_that_is_not_the_stored_one(monkeypatch):
    """Default deny on the value: the right key with the wrong value is not the student's."""
    _prefs(monkeypatch)
    from jobhunt.apply_assist.schema import Resolution

    answers = {**EMPTY, "employment_status": "Student", "sponsorship": "No", "country": "Canada"}
    wrong = [
        ("employment_status", "Self-employed"),
        ("sponsorship", "Yes"),
        ("sponsorship", "Yes, now or in the future"),
        ("country", "United States"),
        ("email", "someone.else@example.com"),
        ("phone", "4045550999"),
        ("full_name", "Alex Rivera"),
        ("first_name", "Alex"),
    ]
    for key, value in wrong:
        res = Resolution(field(key), key, "fill", value=value)
        assert provenance.source_of(res, answers, RESUME) == "", (key, value)


@pytest.mark.parametrize("target", [*CONSENT_BOXES, *CONSENT_LISTS], ids=lambda f: f"{f.kind}:{f.label[:40]}")
def test_a_required_consent_is_left_for_the_student(monkeypatch, target):
    answers = _after_setup(monkeypatch)
    resolutions, passed = click_pass([target], answers)
    assert [describe(r) for r in passed] == []
    # and nothing is typed or ticked at all: it stays on the form for the student
    assert resolutions[0].action in ("ask", "skip"), describe(resolutions[0])


# A student who said yes to everything they can say yes to has still agreed to nothing.
SAID_YES = {
    "onsite_ok": "Yes",
    "willing_to_relocate": "Yes",
    "work_authorization": "Yes",
    "sponsorship": "No",
    "camera_on": "Yes",
}
MORE_CONSENTS = [
    field("Do you authorize us to run a background check?", "radio", YN),
    field("Do you accept our terms of use?", "radio", YN),
    field("Do you agree to the privacy policy?", "select", YN),
    field("I authorize the company to verify my work authorization", "select", YN),
    field("Do you agree to relocate at your own expense?", "radio", YN),
    field("Do you consent to keeping your camera on while we record the interview?", "radio", YN),
    field("I acknowledge that I am willing to work on-site", "select", ["Yes", "I acknowledge"]),
    box("I agree to work on-site"),
    box("I agree to the relocation terms"),
]


@pytest.mark.parametrize(
    "target", [*CONSENT_BOXES, *CONSENT_LISTS, *MORE_CONSENTS], ids=lambda f: f"{f.kind}:{f.label[:40]}"
)
def test_a_stored_yes_is_not_a_consent(monkeypatch, target):
    answers = {**_after_setup(monkeypatch), **SAID_YES}
    resolutions, passed = click_pass([target], answers)
    assert [describe(r) for r in passed] == [], describe(resolutions[0])


def test_a_menu_pick_that_agrees_to_something_blocks_the_click(monkeypatch):
    _prefs(monkeypatch)
    target = field("Are you willing to relocate?")
    outcome = FillOutcome(
        target, "willing_to_relocate", "Yes", "Yes", True,
        picked="Yes, and I agree to binding arbitration", source="stored",
    )
    digest = TriageDigest(1, "u", "greenhouse", [outcome], [], [], [])
    assert submit._digest_blockers(digest, require_sources=True)
    plain = dataclasses.replace(outcome, picked="Yes, I am willing to relocate")
    digest = TriageDigest(1, "u", "greenhouse", [plain], [], [], [])
    assert submit._digest_blockers(digest, require_sources=True) == []


def test_stored_pronouns_go_out_in_the_forms_own_spelling_and_no_other(monkeypatch):
    _prefs(monkeypatch, pronouns="She/Her/Hers")
    target = field("What are your pronouns?", "select", ["He/Him", "She/Her", "They/Them"])
    _, passed = click_pass([target], dict(EMPTY))
    assert [r.value for r in passed] == ["She/Her"]


# ------------------------------------------------------------------ the page itself
_PAGE = """<html><body><form>
<label for="e">Email *</label><input id="e" name="email" type="email" required>
<div><input id="c" name="c" type="checkbox" required><label for="c">I agree to the Privacy Policy *</label></div>
<label for="s">Employment status *</label><select id="s" required><option value=""></option>
<option>Self-employed</option><option>Student</option></select>
<label for="w">From where do you intend to work? *</label><input id="w" type="text" required>
</form></body></html>"""


def test_the_click_lane_never_touches_a_field_it_may_not_send(monkeypatch):
    """The gate runs after the typing; an unsendable value must not even reach the page."""
    from playwright.sync_api import sync_playwright

    from jobhunt.apply_assist import submit_guard

    _prefs(monkeypatch)
    answers = lane_answers(EMPTY, POSTING)
    with sync_playwright() as driver:
        try:
            browser = driver.chromium.launch(headless=True, channel="chrome")
        except Exception:  # noqa: BLE001
            browser = driver.chromium.launch(headless=True)
        page = browser.new_page()
        submit_guard.install(page)
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=_PAGE))
        page.goto("https://job-boards.greenhouse.io/acme/jobs/1")
        digest = fill.run_assist(page, 1, page.url, answers, RESUME, company="Acme", autoapply=True)
        assert page.input_value("#e") == EMAIL
        assert page.is_checked("#c") is False
        assert page.input_value("#s") == ""
        assert page.input_value("#w") == ""
        browser.close()
    assert [o.value for o in digest.filled] == [EMAIL]
    assert submit._digest_blockers(digest, require_sources=True)


# ------------------------------------------------------------------ derived fills (education, timing, citizenship)
# Each derivation is run again on the student's stored facts; the value must equal its output.
from datetime import date  # noqa: E402

from jobhunt.apply_assist.schema import Resolution  # noqa: E402

_EDU = {"degree": "B.S. Computer Science", "gpa": "3.75", "citizenship": "us_citizen"}


def _derived(monkeypatch, target, answers, **standing):
    _prefs(monkeypatch, **standing)
    _, passed = click_pass([target], {**EMPTY, **answers})
    return [r.value for r in passed]


def _forged(monkeypatch, target, key, value, answers, rule="", args=(), **standing):
    _prefs(monkeypatch, **standing)
    res = Resolution(target, key, "fill", value=value, option_rule=rule, option_args=list(args))
    return provenance.source_of(res, {**EMPTY, **answers}, RESUME)


def test_derived_gpa_floor_passes_and_a_rounded_up_gpa_is_refused(monkeypatch):
    menu = field("GPA", "select", ["3.6 out of 4.0", "3.7 out of 4.0", "3.8 out of 4.0"])
    assert _derived(monkeypatch, menu, _EDU) == ["3.7 out of 4.0"]
    assert _forged(monkeypatch, menu, "gpa", "3.8 out of 4.0", _EDU) == ""
    box_ = field("GPA", "text")  # a react-select: the rule is applied to the open menu
    assert _forged(monkeypatch, box_, "gpa", "3.75", _EDU, "gpa_floor", ["3.75"]) == "derived"
    assert _forged(monkeypatch, box_, "gpa", "3.75", _EDU, "gpa_floor", ["3.8"]) == ""


def test_derived_degree_bachelor_passes_and_another_degree_is_refused(monkeypatch):
    menu = field("Degree", "select", ["Associate", "Bachelor of Arts", "Bachelor of Science"])
    assert _derived(monkeypatch, menu, _EDU) == ["Bachelor of Science"]
    assert _forged(monkeypatch, menu, "degree", "Bachelor of Arts", _EDU) == ""
    assert _forged(monkeypatch, menu, "degree", "Master of Science", _EDU) == ""


def test_derived_education_end_dates_pass_and_a_made_up_date_is_refused(monkeypatch):
    year = field("Education End date year", "text")
    month = field("Education End date month", "text")
    stand = {"graduation": "2027-05"}
    assert _forged(monkeypatch, year, "education_end_year", "2027", _EDU, "first_unique_equal",
                   ["2027"], **stand) == "derived"
    assert _forged(monkeypatch, year, "education_end_year", "2026", _EDU, "first_unique_equal",
                   ["2026"], **stand) == ""
    assert _forged(monkeypatch, month, "education_end_month", "May", _EDU, "first_unique_equal",
                   ["May", "May", "5", "05"], **stand) == "derived"
    assert _forged(monkeypatch, month, "education_end_month", "June", _EDU, "first_unique_equal",
                   ["June", "Jun", "6", "06"], **stand) == ""


def test_derived_grad_month_year_passes_and_a_wrong_month_is_refused(monkeypatch):
    ask = "Select your anticipated bachelor's degree graduation date"
    menu = field(ask, "select", ["05/2027", "06/2027", "12/2026"])
    stand = {"graduation": "2027-05", "degree_level": "bachelor"}
    assert _derived(monkeypatch, menu, {}, **stand) == ["05/2027"]
    assert _forged(monkeypatch, menu, "graduation_date", "06/2027", {}, **stand) == ""
    box_ = field(ask, "text")
    assert _forged(monkeypatch, box_, "graduation_date", "05/2027", {}, "grad_month_year",
                   ["2027", "5"], **stand) == "derived"
    assert _forged(monkeypatch, box_, "graduation_date", "06/2027", {}, "grad_month_year",
                   ["2027", "6"], **stand) == ""


def test_not_applicable_is_derived_from_the_stored_degree_level(monkeypatch):
    menu = field("Master's GPA", "select", ["3.0 out of 4.0", "Not Applicable"])
    gpa = {"gpa": "3.75"}
    assert _derived(monkeypatch, menu, gpa, degree_level="bachelor") == ["Not Applicable"]
    # no stored degree level, no master's answer; and never on an undergraduate question
    assert _derived(monkeypatch, menu, gpa) == []
    assert _forged(monkeypatch, field("GPA", "select", ["Not Applicable"]), "gpa",
                   "Not Applicable", gpa, degree_level="bachelor") == ""


def test_derived_internship_start_passes_and_an_earlier_term_is_refused(monkeypatch):
    ask = "Preferred Internship Start Date"
    terms = ["Monday, May 3, 2027 - July 23, 2027", "Monday, June 7, 2027 - August 27, 2027"]
    menu = field(ask, "select", terms)
    stand = {"earliest_start": date(2027, 5, 10)}
    assert _derived(monkeypatch, menu, {}, **stand) == [terms[1]]
    assert _forged(monkeypatch, menu, "start_date", terms[0], {}, **stand) == ""
    box_ = field(ask, "text")
    assert _forged(monkeypatch, box_, "start_date", "May 10, 2027", {}, "internship_start",
                   ["2027-05-10", ""], **stand) == "derived"
    assert _forged(monkeypatch, box_, "start_date", "May 10, 2027", {}, "internship_start",
                   ["2027-04-01", ""], **stand) == ""


def test_derived_degree_completed_only_after_the_graduation_date(monkeypatch):
    ask = "What is your highest level of education completed?"
    menu = field(ask, "select", ["High school", "Bachelor of Science", "Master's"])
    past = {"graduation": "2025-05", "degree_level": "bachelor"}
    assert _derived(monkeypatch, menu, _EDU, **past) == ["Bachelor of Science"]
    future = {"graduation": "2099-05", "degree_level": "bachelor"}
    assert _derived(monkeypatch, menu, _EDU, **future) == []
    assert _forged(monkeypatch, menu, "degree_completed", "Bachelor of Science", _EDU, **future) == ""
    assert _forged(monkeypatch, menu, "degree_completed", "Master's", _EDU, **past) == ""


def test_auto_send_never_answers_a_citizenship_or_export_question(monkeypatch):
    """Even the plain wordings: one added word flips what a Yes means, so these are the
    student's to answer. Handoff mode may still pre-fill them (test_citizenship.py)."""
    status = field(
        "Citizenship Status", "select", ["U.S. Citizen", "Lawful Permanent Resident", "Other"]
    )
    person = field("Are you a U.S. person under ITAR?", "select", ["Yes", "No"])
    export = field("Would you require an export license to work here?", "select", ["Yes", "No"])
    for target in (status, person, export):
        assert _derived(monkeypatch, target, _EDU) == []
    assert _forged(monkeypatch, status, "citizenship", "U.S. Citizen", _EDU) == ""


# Each was sent with a false answer before this guard (audit of 2026-12-11).
TWISTED = [
    "Under export control regulations (ITAR/EAR), are you any of the following: a non-U.S. "
    "citizen, a foreign national, or a citizen of a country other than the United States?",
    "Export control: are you any of the following? Foreign national; not a citizen of the "
    "United States; dual citizen of an embargoed country",
    "ITAR: are you any of the following - a U.S. citizen who also holds citizenship of another country?",
    "Are you a U.S. citizen (not a permanent resident)?",
    "Are you a U.S. citizen and not a permanent resident or dual national?",
    "Are you a U.S. person? Select Yes only if you are not a U.S. citizen.",
    "Are you a U.S. person as defined by ITAR? Note: permanent residents are NOT U.S. persons for this role.",
    "Are you a U.S. citizen or lawful permanent resident and willing to undergo a background "
    "investigation and drug test?",
    "Are you a U.S. citizen, permanent resident or protected individual, and have you lived "
    "outside the US in the last 5 years?",
    "Would you require an export license to access EAR99 items? (Answer Yes if you hold "
    "citizenship in any other country.)",
]


@pytest.mark.parametrize("label", TWISTED)
@pytest.mark.parametrize("status", ["us_citizen", "permanent_resident", "other"])
def test_a_twisted_citizenship_question_is_left_for_the_student(monkeypatch, label, status):
    answers = {"citizenship": status, "sponsorship": "No", "work_authorization": "Yes"}
    for kind in ("select", "radio"):
        assert _derived(monkeypatch, field(label, kind, ["Yes", "No"]), answers) == []
    assert _derived(monkeypatch, field(label, "text"), answers) == []
    # and handoff mode does not pre-fill it either
    assert citizenship.answer(field(label, "select", ["Yes", "No"]), answers) is None


@pytest.mark.parametrize(
    "target",
    [
        field("Major GPA", "select", ["2.5 - 2.99", "3.0 - 3.29", "3.3 - 3.69"]),
        field("Major GPA", "text"),
        field("GPA in your major (out of 4.0)", "text"),
    ],
)
def test_the_overall_gpa_is_never_sent_as_the_major_gpa(monkeypatch, target):
    assert _derived(monkeypatch, target, {"gpa": "3.17"}) == []


# Each says what Yes or No means, so a stored answer can come out backwards.
INSTRUCTED = [
    "Will you require sponsorship? (Select No if you require sponsorship)",
    "Would you need sponsorship now or later? Answer Yes if you are on F-1 OPT.",
    'Do you require visa sponsorship? Please choose "No" if you will need it later.',
    "Are you legally authorized to work in the United States? (No = I am authorized)",
]


@pytest.mark.parametrize("label", INSTRUCTED)
def test_a_question_that_redefines_yes_and_no_is_left_for_the_student(monkeypatch, label):
    answers = {"sponsorship": "No", "work_authorization": "Yes"}
    for kind in ("select", "radio"):
        assert _derived(monkeypatch, field(label, kind, ["Yes", "No"]), answers) == []


def test_a_plain_sponsorship_question_still_goes_out(monkeypatch):
    plain = field("Will you now or in the future require sponsorship?", "select", ["Yes", "No"])
    assert _derived(monkeypatch, plain, {"sponsorship": "No"}) == ["No"]


@pytest.mark.parametrize(
    "label,options",
    [
        ("Which of these describes you?", ["U.S.A. citizen", "Other"]),
        ("Please confirm your status", ["US  Person under the Export Administration Regulations", "No"]),
        ("Are you authorized to access controlled technology?", ["Yes", "No"]),
    ],
)
def test_citizenship_wording_in_the_choices_is_left_for_the_student(monkeypatch, label, options):
    res = Resolution(field(label, "select", options), "work_authorization", "fill", value=options[0])
    _prefs(monkeypatch)
    assert provenance.source_of(res, {**EMPTY, "work_authorization": options[0]}, RESUME) == ""


# ------------------------------------------------------------------ legal yes/no questions
YES_NO = ["Yes", "No"]
NOT_PLAIN = [
    ("Are you authorized to work in the US without sponsorship?", YES_NO),
    ("Are you authorized to work in the US without the need for visa sponsorship?", YES_NO),
    ("Are you free of any sponsorship requirement?", YES_NO),
    ("Will you require sponsorship? (type No if you require sponsorship)", YES_NO),
    ("Will you require sponsorship? Reply with the option No if you will.", YES_NO),
    ("Are you NOT in need of sponsorship?", YES_NO),
    ("Can you work without visa support?", YES_NO),
    ("Will you now or in the future require sponsorship?",
     ["No, I do require sponsorship", "Yes, I will not require sponsorship"]),
    ("Will you now or in the future require sponsorship?", ["Yes, I will not require", "No, I do require"]),
    ("Are you authorized to work in the US?", ["No, I am authorized", "Yes, I am not authorized"]),
    ("Sponsorship", ["Yes, I need no sponsorship", "No, I need sponsorship"]),
    ("Are you authorized to work in the US for any employer?", YES_NO),
    ("Are you permanently authorized to work in the United States?", YES_NO),
    ("Are you authorized to work in the US and will you never need sponsorship?", YES_NO),
    ('Are you authorized to work in Canada?', YES_NO),
    ('Are you authorized to work in the UK?', YES_NO),
    ('Are you eligible to work in our Sunday shift?', YES_NO),
    ('Are you eligible to work overtime?', YES_NO),
    ('Do you know anyone who will need sponsorship?', YES_NO),
    ('Would you need us to withdraw your sponsorship?', YES_NO),
    ('Will you require sponsorship to attend our conference?', YES_NO),
    ('Do you require sponsorship for a TN visa?', YES_NO),
]


@pytest.mark.parametrize("label,options", NOT_PLAIN)
@pytest.mark.parametrize("status", [("Yes", "Yes"), ("Yes", "No"), ("No", "Yes")])
def test_only_the_plain_legal_question_is_answered(monkeypatch, label, options, status):
    answers = {"work_authorization": status[0], "sponsorship": status[1]}
    for kind in ("select", "radio"):
        assert _derived(monkeypatch, field(label, kind, options), answers) == []


PLAIN = [
    ("Are you legally authorized to work in the United States?", "Yes"),
    ("Are you currently eligible to work in the U.S.?", "Yes"),
    ("Will you now or in the future require sponsorship?", "No"),
    ("Do you now, or will you in the future, require sponsorship for employment visa status (e.g. H-1B)?", "No"),
    ("Will you require visa sponsorship to work in the United States?", "No"),
    ("Will you now or in the future require sponsorship for employment visa status (e.g., H-1B visa status)?", "No"),
    ("Are you authorized to work in the US? *", "Yes"),
]


@pytest.mark.parametrize("label,want", PLAIN)
def test_the_everyday_legal_questions_still_go_out(monkeypatch, label, want):
    answers = {"work_authorization": "Yes", "sponsorship": "No"}
    for kind in ("select", "radio"):
        assert _derived(monkeypatch, field(label, kind, ["Yes", "No"]), answers) == [want]


@pytest.mark.parametrize("label", ["Are you unable to relocate?", "Are you not willing to relocate?"])
def test_a_negated_question_is_left_for_the_student(monkeypatch, label):
    assert _derived(monkeypatch, field(label, "radio", YES_NO), {"willing_to_relocate": "Yes"}) == []


NOT_THE_RELOCATION_QUESTION = [
    "Are you currently relocating?",
    "Do you need relocation assistance?",
    "Do you have relatives who relocated here?",
    "Will you require relocation?",
    "Would relocation be a dealbreaker?",
    "Are you planning to relocate?",
]


@pytest.mark.parametrize("label", NOT_THE_RELOCATION_QUESTION)
def test_only_the_relocation_question_gets_the_relocation_answer(monkeypatch, label):
    for kind in ("select", "radio"):
        assert _derived(monkeypatch, field(label, kind, YES_NO), {"willing_to_relocate": "Yes"}) == []


def test_the_relocation_question_still_goes_out(monkeypatch):
    asked = field("Are you willing to relocate?", "radio", YES_NO)
    assert _derived(monkeypatch, asked, {"willing_to_relocate": "Yes"}) == ["Yes"]


@pytest.mark.parametrize("label", [
    "Are you able to work on-site 5 days a week?",
    "Would you be available to work in person full-time?",
    "Are you comfortable working in the office five days per week?",
])
def test_open_to_an_office_is_not_a_promise_of_how_often(monkeypatch, label):
    for kind in ("select", "radio"):
        assert _derived(monkeypatch, field(label, kind, YES_NO), {"onsite_ok": "Yes"}) == []


_STUDIES = {"school": "Example State University", "degree": "B.S. Computer Science, GPA 3.8, May 2027"}


@pytest.mark.parametrize("label", [
    "High school GPA",
    "High school attended",
    "Graduate school attended",
    "High school graduation date",
    "Highest degree of your parents",
])
def test_a_question_about_other_studies_is_left_for_the_student(monkeypatch, label):
    assert _derived(monkeypatch, field(label, "text"), _STUDIES) == []


def test_derived_how_heard_synonym_passes_and_google_is_refused(monkeypatch):
    menu = field("How did you hear about us?", "select", ["Career Page", "Google", "LinkedIn"])
    said = {"how_heard": "Company website"}
    args = ["Company website", "Coinbase"]
    assert _derived(monkeypatch, menu, said) == ["Career Page"]
    assert _forged(monkeypatch, menu, "how_heard", "Career Page", said, "how_heard_synonym", args) == "derived"
    assert _forged(monkeypatch, menu, "how_heard", "Google", said, "how_heard_synonym", args) == ""
    assert _forged(monkeypatch, menu, "how_heard", "Career Page", {"how_heard": "LinkedIn"}, "how_heard_synonym", args) == ""


def test_derived_citizenship_us_person_category_list_and_a_tampered_pick_are_refused(monkeypatch):
    ask = "Are you a US Person under ITAR (22 CFR §120.15)? Please select appropriate response:"
    options = ["US citizen", "Lawful permanent resident (ie green card holder)",
               "Other work authorization or visa status", "Not a US person"]
    menu = field(ask, "select", options)
    # v0.1.4: auto-send never answers citizenship or ITAR, whatever the option list
    assert _derived(monkeypatch, menu, _EDU) == []
    assert _forged(monkeypatch, menu, "citizenship", "US citizen", _EDU) == ""
    assert _forged(monkeypatch, menu, "citizenship", "Lawful permanent resident (ie green card holder)", _EDU) == ""
    assert _forged(monkeypatch, menu, "citizenship", "Not a US person", _EDU) == ""
    assert _forged(monkeypatch, menu, "citizenship", "US citizen", {}) == ""


def test_derived_seeking_term_passes_and_a_tampered_answer_is_refused(monkeypatch):
    summer = field("Are you seeking a Summer internship?", "radio", ["Yes", "No"])
    fall_coop = field("Are you seeking a Fall co-op?", "radio", ["Yes", "No"])
    both = {"terms": ["summer"], "seeking": ["internship"]}
    assert _derived(monkeypatch, summer, {}, **both) == ["Yes"]
    assert _derived(monkeypatch, fall_coop, {}, **both) == ["No"]
    assert _forged(monkeypatch, summer, "seeking_term", "Yes", {}, **both) == "derived"
    assert _forged(monkeypatch, summer, "seeking_term", "No", {}, **both) == ""
    assert _forged(monkeypatch, fall_coop, "seeking_term", "Yes", {}, **both) == ""
    box_ = field("Are you seeking a Summer internship?", "text")  # a react-select
    assert _forged(monkeypatch, box_, "seeking_term", "Yes", {}, "yes_no", ["Yes"], **both) == "derived"
    assert _forged(monkeypatch, box_, "seeking_term", "No", {}, "yes_no", ["No"], **both) == ""
    # terms unset, or internships not sought: nothing derived
    assert _derived(monkeypatch, summer, {}, seeking=["internship"]) == []
    assert _derived(monkeypatch, summer, {}, terms=["summer"], seeking=["new_grad"]) == []
    assert _forged(monkeypatch, summer, "seeking_term", "Yes", {}, seeking=["internship"]) == ""
    # a label naming no term is not this question
    plain = field("Are you seeking an internship?", "radio", ["Yes", "No"])
    assert _derived(monkeypatch, plain, {}, **both) == []


def test_derived_self_identification_passes_and_a_tampered_pick_is_refused(monkeypatch):
    gender = field("Gender", "select", ["Male", "Female", "Non-binary", "Decline to self-identify"])
    mine = {"gender": "Male"}
    assert _derived(monkeypatch, gender, mine) == ["Male"]
    assert _forged(monkeypatch, gender, "gender", "Male", mine) == "derived"
    assert _forged(monkeypatch, gender, "gender", "Female", mine) == ""  # not what they stored
    assert _forged(monkeypatch, gender, "gender", "Male", {}) == ""  # nothing stored
    assert _forged(monkeypatch, gender, "gender", "Male", {"gender": "Decline"}) == ""
    assert _forged(monkeypatch, gender, "gender", "Decline to self-identify", {}) == "eeo_decline"
    bundled = field(
        "Race/Ethnicity", "select",
        ["White (Not Hispanic or Latino)", "Asian (Not Hispanic or Latino)", "Decline to self-identify"],
    )
    said = {"race_ethnicity": "Asian", "hispanic_latino": "No"}
    assert _derived(monkeypatch, bundled, said) == ["Asian (Not Hispanic or Latino)"]
    option = "Asian (Not Hispanic or Latino)"
    assert _forged(monkeypatch, bundled, "race_ethnicity", option, said) == "derived"
    assert _forged(monkeypatch, bundled, "race_ethnicity", option, {"race_ethnicity": "Asian"}) == ""
    assert _forged(monkeypatch, bundled, "race_ethnicity", option, {**said, "hispanic_latino": "Yes"}) == ""
    assert _forged(monkeypatch, bundled, "race_ethnicity", "White (Not Hispanic or Latino)", said) == ""
    box_ = field("Gender", "text")  # a react-select: the rule is applied to the open menu
    args = ["gender", "Male", "", "0"]
    assert _forged(monkeypatch, box_, "gender", "Male", mine, "self_id", args) == "derived"
    assert _forged(monkeypatch, box_, "gender", "Male", mine, "self_id", ["gender", "Female", "", "0"]) == ""
    assert _forged(monkeypatch, box_, "gender", "Male", {}, "self_id", args) == ""
