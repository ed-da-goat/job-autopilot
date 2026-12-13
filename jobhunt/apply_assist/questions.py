"""The questions that park a form, grouped so the student answers each once.

A parked posting's blockers name the form questions the stored answers did not cover. This
module turns those blocker strings into questions with a stable id, decides which ones a
stored answer may settle, and says which standard questions most forms ask.

Two kinds of id:
- a canonical key from keys.py ("onsite_ok"): the answer is stored under that key, exactly as
  `apply-profile` would, so every later form the classifier names that key fills it;
- "custom:<normalised label>": a question the classifier names nothing for. The answer is
  stored under that id and solve._custom_answer fills a later field with the same label.

The id is the only thing both sides share, so one normaliser serves the parser here and the
resolver there. Consent, legal attestations, essays and questions that depend on the company
are never stored: the student answers those on the form.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata

from jobhunt.apply_assist.keys import POSTING_DERIVED_KEYS, SENSITIVE_KEYS, YES_NO_KEYS

CUSTOM_PREFIX = "custom:"
_LABEL_CHARS = 60  # a label up to this long is its own id; a longer one keeps this much plus a hash
_HASH_CHARS = 12
_CLIP_AT = 120  # submit._clip: a gate blocker clips a longer label to 117 characters plus "..."

AGE_18_ID = "custom:are you at least 18 years old"

# Questions most forms ask that the student's basic profile does not already settle, counted
# over the required questions of the 30 saved dev forms (tests/fixtures/forms/dev) as the
# number of forms asking each (canonical key from keys.classify): sponsorship 19,
# work_authorization 17, how_heard 9, country 8, onsite_ok 7, location 6,
# willing_to_relocate 3, salary_expectation 3, notice_period 2, start_date 1.
# Every key has one fixed wording and, for yes/no keys, one meaning: the stored Yes or No is
# what the engine types on every later form that names the key.
STANDARD: dict[str, str] = {
    "sponsorship": "Will you now or in the future require visa sponsorship to work in the United States?",
    "work_authorization": "Are you legally authorized to work in the United States?",
    "how_heard": "How did you hear about us?",
    "country": "Which country do you live in?",
    "onsite_ok": "Are you open to working in person in an office?",
    "location": "Where do you live (city and state)?",
    "willing_to_relocate": "Are you willing to relocate for a job?",
    "salary_expectation": "What are your salary expectations?",
    "notice_period": "What is your notice period?",
    "start_date": "When is the earliest you could start?",
    "address_street": "What is your street address?",
    "address_city": "Which city do you live in?",
    "address_state": "Which state do you live in?",
    "address_zip": "What is your postal code?",
    # No classifier key for the age question: it is stored under its own whole-label id, like
    # any question the classifier names nothing for, and fills a later form that asks it so.
    AGE_18_ID: "Are you at least 18 years old?",
}
# Keys a parked form may also name; they get the same single-wording treatment.
OTHER_WORDING: dict[str, str] = {
    "school": "Which school do you attend?",
    "degree": "What degree are you earning or have you earned?",
    "current_company": "Who is your current or most recent employer?",
    "current_title": "What is your current or most recent job title?",
    "github": "What is your GitHub profile link?",
    "website": "What is your website or portfolio link?",
}
WORDING: dict[str, str] = {**STANDARD, **OTHER_WORDING}

# The applicant swears to something in the first person, or the answer itself is the oath ("By
# selecting Yes, I confirm ..."). A question addressed to the student ("Can you confirm you
# can work onsite?") is not this: it has no "I" doing the confirming.
_CERT_VERBS = (
    r"confirm|verify|swear|represent|warrant|declare|acknowledge|attest|certify|affirm|agree|"
    r"consent|authori[sz]e|understand"
)
CERTIFYING_WORDING = (
    rf"|\bi\s+(?:(?:hereby|do|also|further|solemnly|expressly|fully)\s+)*(?:{_CERT_VERBS})\b"
    r"|\bi\s+am\s+(?:hereby\s+)?(?:confirming|verifying|certifying|attesting|representing|"
    r"affirming|declaring|swearing|acknowledging)\b"
    r"|\bby\s+(?:selecting|checking|clicking|choosing|ticking|marking|answering|submitting|"
    r"entering|ticking|pressing)\b"
)
_CONSENT = re.compile(
    r"\b(consent|agree|certify|certif|acknowledg|attest|affirm|declare|authori[sz]e us"
    r"|authori[sz]e the company|background check|privacy|data (?:processing|protection)"
    r"|terms|true and (?:complete|accurate)|i understand|under penalty|signature)"
    + CERTIFYING_WORDING,
    re.I,
)
_ESSAY = re.compile(
    r"\b(tell us|describe|why |explain|share an example|in your own words|walk us through"
    r"|cover letter|what interests|what excites|what motivates|elaborate)",
    re.I,
)
# "Have you ever worked at <company>?", "Do you currently work for <company>?": the answer is
# about the company, so one stored answer can never serve the next form. Over-matching is safe:
# the student answers on the form.
_COMPANY_DEPENDENT = re.compile(
    r"\b(?:(?:ever|currently|previously|formerly|already)\s+(?:been\s+)?(?:work(?:ed)?|employed|"
    r"interned|applied|interviewed)|work(?:s|ed)?\s+(?:for|at|with)|employed\s+(?:by|at|with)|"
    r"(?:an?\s+)?(?:current|former)\s+(?:employee|intern))\b",
    re.I,
)
# Labels that point at THIS posting ("the qualifications listed under ...", "your top location
# preference"): the right answer changes with the posting, so one stored answer is never reused.
_POSTING_SPECIFIC = re.compile(
    r"\b(?:listed\s+(?:above|below|under|in|on)|(?:described|outlined|stated|mentioned)\s+(?:above|below|in)"
    r"|(?:as\s+)?(?:above|below)\s+(?:listed|described)"
    r"|in\s+(?:this|the\s+above|the\s+below)\s+(?:job|posting|position|role|description|listing|internship)"
    r"|the\s+(?:essential|minimum|basic|preferred|required|stated|listed)\s+(?:qualifications?|requirements?|skills)"
    r"|(?:essential|minimum|basic|preferred|required)\s+qualifications"
    r"|the\s+requirements?\s+(?:above|below|listed|for\s+this)"
    r"|this\s+(?:position|role|internship|job|opportunity)\s+requires"
    r"|(?:location|office|site|team|city)\s+preferences?|preferred\s+(?:office|location|site|team|city)"
    r"|which\s+(?:locations?|offices?|sites?|teams?|cit(?:y|ies))"
    r"|why\s+(?:do\s+you\s+want|are\s+you\s+interested\s+in)\s+(?:this|our|the|working)"
    r"|(?:upcoming|pending|other|competing)\s+offers?(?:\s+deadlines?)?|offer\s+deadlines?)\b",
    re.I,
)
_FOLLOW_UP = re.compile(r"^(if|please)\b.*\b(explain|specify|describe|elaborate|list)\b", re.I)
_YES_NO_LEAD = re.compile(
    r"^(are|do|does|did|have|has|had|will|would|can|could|is|were|was)\b", re.I
)


# Required-marker glyphs a form draws beside a label: asterisk, heavy asterisk (U+2731), low
# asterisk (U+204E), full-width asterisk (U+FF0A), asterisk operator (U+2217), small asterisk.
REQUIRED_MARKS = "*\u2731\u204e\uff0a\u2217\ufe61\u2732\u2733"
_MARKS = re.compile(f"[{REQUIRED_MARKS}]")


def clean_label(label: str) -> str:
    """The label as the student reads it: no required marker, no "(required)"."""
    text = re.sub(r"[\(\[]\s*required\s*[\)\]]", " ", str(label or ""), flags=re.I)
    return " ".join(_MARKS.sub(" ", text).split())


def norm_label(label: str) -> str:
    """The whole label, lower-cased, words only. Never clipped: two questions that share their
    first words and differ at the end are two questions (a wrong reuse is a false submit)."""
    words = re.sub(r"[^a-z0-9]+", " ", clean_label(label).casefold()).split()
    return " ".join(words)


def is_clipped(label: str) -> bool:
    """True for a label the gate blocker cut short ("..."): the whole question is not known."""
    text = clean_label(label)
    return len(text) >= _CLIP_AT - 2 and text.endswith("...")


def custom_key(label: str) -> str:
    """custom:<whole normalised label>; a label past 60 characters keeps its first 47, then a
    hash of the whole, so the key stays short and still tells the full text apart."""
    words = norm_label(label)
    if len(words) <= _LABEL_CHARS:
        return CUSTOM_PREFIX + words
    digest = hashlib.sha256(words.encode("utf-8")).hexdigest()[:_HASH_CHARS]
    return f"{CUSTOM_PREFIX}{words[:47].rstrip()}~{digest}"


# Wordings of the age question that mean exactly "are you at least 18". Each is matched against
# the whole normalised label, so a question that adds anything (a citizenship, another age, a
# person) is not the age question.
_AGE_18_WORDINGS = re.compile(
    r"are you (?:at least|over|older than) (?:the age of )?(?:18|eighteen)(?: years?(?: of age| old)?)?"
    r"|are you (?:18|eighteen)(?: years?(?: of age| old)?)?(?: or (?:older|over))?"
    r"|are you (?:at least|over) (?:18|eighteen) years of age or older"
)


def stored_id(key: str, label: str) -> str:
    """The id a stored answer lives under. A standard question asked in other words
    ("Are you at least 18 years of age?") reads the answer stored for the standard wording."""
    if key != AGE_18_ID and _AGE_18_WORDINGS.fullmatch(norm_label(label)):
        return AGE_18_ID
    return key


def is_custom(key: str) -> bool:
    return str(key).startswith(CUSTOM_PREFIX) and len(key) > len(CUSTOM_PREFIX)


def is_posting_specific(label: str) -> bool:
    """The label points at this posting (its listed qualifications, its locations or teams)."""
    return bool(_POSTING_SPECIFIC.search(clean_label(label)))


def is_company_dependent(label: str) -> bool:
    text = clean_label(label)
    return bool(_COMPANY_DEPENDENT.search(text) or _POSTING_SPECIFIC.search(text))


def is_consent_option(option: str) -> bool:
    """An option that says the student agrees to, certifies or consents to something."""
    return bool(_CONSENT.search(str(option or "")))


def refusal(question_id: str, label: str = "", own_words_ok: bool = False) -> str:
    """Why this question is not stored ("" when it may be). Plain words for the student."""
    if question_id in SENSITIVE_KEYS or question_id in POSTING_DERIVED_KEYS:
        return "answer this one on the form yourself: it depends on the company or on you alone."
    if not is_custom(question_id):
        return "" if question_id in WORDING else "answer this one on the form yourself."
    text = clean_label(label) or question_id[len(CUSTOM_PREFIX):]
    if is_clipped(text):
        return "answer this one on the form yourself: the question is too long to tell it apart."
    if _CONSENT.search(text):
        return "answer this one on the form yourself: it is a consent or legal statement."
    if not own_words_ok and (_ESSAY.search(text) or _FOLLOW_UP.search(text)):
        return "answer this one on the form yourself: it needs your own words."
    if len(norm_label(text).split()) < 3:
        return "answer this one on the form yourself: the question is too short to tell what it asks."
    return ""


def kind_of(question_id: str, label: str = "") -> str:
    if question_id in YES_NO_KEYS:
        return "yesno"
    if is_custom(question_id) and _YES_NO_LEAD.match(clean_label(label)):
        return "yesno"
    return "text"


def question_from_blocker(blocker: str) -> tuple[str, str] | None:
    """(label, key or "") for a gate blocker that a stored answer could settle, else None.
    "required field needs a human: LABEL (no stored answer for 'K')" is keyed; "(unrecognized
    field)" and "required question is unanswered: LABEL" are not."""
    text = " ".join(str(blocker).split())
    low = text.lower()
    if low.startswith("required field needs a human:"):
        body = text.split(":", 1)[1].strip()
        if not body.endswith(")") or " (" not in body:
            return None
        label, why = body[:-1].rsplit(" (", 1)
        found = re.fullmatch(r"no stored answer for '([a-z_]+)'", why.strip())
        if found:
            return clean_label(label), found.group(1)
        if why.strip() == "unrecognized field":
            return clean_label(label), ""
        return None
    if low.startswith("required question is unanswered:"):
        return clean_label(text.split(":", 1)[1]), ""
    return None


def storable_question(blocker: str) -> dict | None:
    """{id, label, key, kind} when one stored answer could settle this gate blocker, else None."""
    parsed = question_from_blocker(blocker)
    if parsed is None:
        return None
    label, key = parsed
    if not key and is_clipped(label):
        return None  # cut short by the gate: a later form's whole label could never match
    qid = key or (custom_key(label) if norm_label(label) else "")
    if not qid or refusal(qid, label) or (is_custom(qid) and is_company_dependent(label)):
        return None  # about the company: never offered, never stored from the questions list
    shown = WORDING.get(qid) or label
    return {"id": qid, "label": shown, "key": key, "kind": kind_of(qid, shown)}


_REASON_TAILS = {"answer it yourself", "never clicked a second time"}


def blockers_of(item: dict) -> list[str]:
    """The item's blockers; an item with none lists its reason's parts (the reason joins them
    with "; ", which leaves the tails of two blockers loose: those are dropped)."""
    listed = [str(b) for b in (item.get("blockers") or []) if str(b).strip()]
    if listed:
        return listed
    return [p for p in str(item.get("reason") or "").split("; ")
            if p.strip() and p.strip().lower() not in _REASON_TAILS]


def questions_of(item: dict) -> list[dict]:
    """The storable questions one needs-you item is waiting on: {id, label, key, kind}."""
    found: dict[str, dict] = {}
    for blocker in blockers_of(item):
        q = storable_question(blocker)
        if q is not None and q["id"] not in found:
            found[q["id"]] = q
    return list(found.values())


# --- answers that belong to one posting ---------------------------------------------------------
# A question about the company or the posting cannot be answered once for every form, but the
# student can answer it for ONE posting. That answer is stored under "job:<posting id>:<label>",
# is read only for that posting's form (solve._job_answer) and is never matched to another.

JOB_PREFIX = "job:"
_MAX_OPTIONS = 100


# A label that appears more than once on one form is told apart by where it sits: the label, this
# separator, then the context (the nearest preceding label that is not a duplicate, and the
# headings). No parenthesis, so a blocker "LABEL (reason)" still splits at its reason.
CONTEXT_SEP = " -- under: "


def utf16_len(text: str) -> int:
    """The length a browser's maxlength counts: UTF-16 code units (an emoji is two)."""
    return len(str(text).encode("utf-16-le")) // 2


def job_label(label: str, context: str = "") -> str:
    """The label a per-job answer is keyed and shown by: the label alone, or with its context."""
    ctx = " ".join(str(context or "").split())
    base = clean_label(label)
    return f"{base}{CONTEXT_SEP}{ctx}" if ctx and base else base


def split_context(label: str) -> tuple[str, str]:
    """(the label, its context) for a label built by job_label; context is "" for a plain one."""
    base, sep, ctx = str(label or "").partition(CONTEXT_SEP)
    return (base, ctx.strip()) if sep else (str(label or ""), "")


def assign_contexts(fields: list) -> list:
    """Mark every field whose normalised label appears more than once in this scan: `dup_label`
    is set, and `context` is the nearest preceding non-duplicate field's label plus the heading
    chain. A duplicate left with no context, or two sharing one, keeps `context` empty (the
    per-job answer is then never used: the question is parked for the student)."""
    # A field inside a group about someone else never takes a per-job answer, so it does not
    # compete with the student's own field for the label.
    def _own(f) -> bool:
        return not section_is_other_person(f.section_text())

    counts: dict[str, int] = {}
    for f in fields:
        key = norm_label(getattr(f, "label", "") or "")
        if key and _own(f):
            counts[key] = counts.get(key, 0) + 1
    last_plain = ""
    for f in fields:
        key = norm_label(getattr(f, "label", "") or "")
        if not key or not _own(f) or counts[key] < 2:
            if key and getattr(f, "kind", "") not in ("file", "checkbox"):
                last_plain = clean_label(f.label)
            continue
        f.dup_label = True
        chain = [" ".join(str(h).split()) for h in (getattr(f, "sections", None) or []) if str(h).strip()]
        parts = [*reversed(chain), last_plain] if last_plain else list(reversed(chain))
        f.context = " ".join(re.sub(r"[()\[\]]", " ", " > ".join(p for p in parts if p)).split())[:70]
    seen: dict[str, int] = {}
    for f in fields:
        if getattr(f, "dup_label", False):
            k = norm_label(job_label(f.label, f.context))
            seen[k] = seen.get(k, 0) + 1
    for f in fields:
        if getattr(f, "dup_label", False) and seen.get(norm_label(job_label(f.label, f.context)), 0) > 1:
            f.context = ""
    return fields


def job_key(posting_id: int, label: str) -> str:
    """job:<posting id>:<whole normalised label>. Never clipped: two labels, two keys."""
    return f"{JOB_PREFIX}{int(posting_id)}:{norm_label(label)}"


# A long-text box is answerable per job only when its label reads as a prompt (a positive rule:
# deny-lists leaked typed-out consents), and is not a typed signature, initials or "type YES".
_PROMPT_START = re.compile(
    r"^(?:(?:please\s+)?(?:describe|explain|share)|tell\s+us|why|what|how|in\s+\d+\s+words|briefly"
    r"|if\s+yes,?\s+please\s+explain)\b",
    re.I,
)
_TYPE_VERB = re.compile(r"\b(?:type|enter|sign|e-?sign)\b", re.I)
_TYPE_TARGET = re.compile(
    r"\b(?:name|initials?|signature|yes|agree|confirm|certify|acknowledge|consent)\b"
    r"|read and understood|opt[\s-]*in",
    re.I,
)


def essay_prompt(label: str) -> bool:
    """Whether a long-text label reads as a prompt for the student's own words."""
    text = clean_label(label)
    if not text or (_TYPE_VERB.search(text) and _TYPE_TARGET.search(text)):
        return False
    return text.endswith("?") or bool(_PROMPT_START.match(text))


def job_refusal(label: str, section: str = "", has_options: bool = False, company: str = "",
                essay: bool = False) -> str:
    """Why a question may not be answered even for one posting ("" when it may be): consent,
    legal and signature statements, essays, a label cut short, one too short to tell what it asks.
    A legal or test-score question is answerable only in the forms `own_legal_form` allows, and
    never inside a group headed for someone else (`section`). `essay` (a long-text box, set by the
    callers that hold the scanned kind) lets a question that asks for the student's own words
    through; consent, legal, signature, clipped and too-short labels are still refused."""
    label = split_context(label)[0]
    text = clean_label(label)
    if not norm_label(text):
        return "answer this one on the form yourself."
    if essay and not essay_prompt(text):
        return "answer this one on the form yourself: it does not read as a question about you."
    why = refusal(custom_key(text), text, own_words_ok=essay)
    if _JOINT_RE.search(text.casefold()) and re.search(
        r"sponsor|citizen|visa|authori[sz]|nationalit|green ?card|clearance|export", text, re.I
    ):
        return "answer this one on the form yourself: it asks about you and someone else."
    if is_legal_label(text) or is_test_score_label(text) or re.search(r"\bapplies to you\b", text, re.I):
        if section_is_other_person(section) or not own_legal_form(text, has_options, company):
            return "answer this one on the form yourself: it may ask about someone else."
        # "Citizenship Status" and "SAT Score" are two words, but they say exactly what they ask.
        if why and "too short" in why:
            return ""
    return why


# A standardized-test score box ("SAT Score", "ACT Composite Score"): the student's own number.
_TEST_ACRONYM_RE = re.compile(r"\b(?:SAT|ACT|GRE|GMAT|LSAT|MCAT|TOEFL|IELTS)\b")


def is_test_score_label(label: str) -> bool:
    text = clean_label(label)
    return bool(_TEST_ACRONYM_RE.search(text) and re.search(r"score|result|composite|percentile", text, re.I))


# --- who a legal or test-score question is about ------------------------------------------------
# A positive allowlist: a legal or test-score label is the student's own to answer only in one of
# three forms; anything else holding those words is left on the form (deny-lists leaked).
_LEGAL_NOUN = (
    r"(?:country of citizenship|citizenship status|citizenship|nationality|work authori[sz]ation|"
    r"authori[sz]ation to work|work eligibility|visa status|visa sponsorship|sponsorship|"
    r"(?:sat|act|gre|gmat|lsat|mcat|toefl|ielts)(?: composite| total| math| verbal)? scores?)"
)
_HEADING_WORDS = frozenset(
    "citizenship citizen nationality country of work authorization authorisation sponsorship visa "
    "us u s the status employment eligibility legal sat act gre gmat lsat mcat toefl ielts score "
    "scores result results composite total percentile test math verbal".split()
)
_OWN_STARTS = re.compile(r"(?:are|do|will|have|can) you\b|what is your " + _LEGAL_NOUN + r"$")
# Words that may follow "your" in a question about the student himself.
_YOUR_OK = frozenset(
    "citizenship nationality work authorization authorisation sponsorship visa status current "
    "legal country employment eligibility sat act gre gmat lsat mcat toefl ielts composite total "
    "math verbal score scores residence application employer company job position office "
    "location".split()
)
_ANOTHER_ONE = re.compile(
    r"\b(?:he|she|him|her|his|hers|they|them|their|theirs|someone|somebody|"
    r"employee|candidate|referr\w*|referral|friend|colleague|coworker|spouse|partner|"
    r"family|member|relative|contact|husband|wife|mother|father|fiance|caregiver|grandparent|"
    r"uncle|aunt|cousin|in-?law|beneficiar(?:y|ies)|nominees?|applicants?|dependents?|"
    r"(?<!\bin )(?<!\bus )persons?)\b"
)


# "you" paired with anyone else in one question.
_JOINT_RE = re.compile(
    r"\byou\s*(?:or|and|&|/|,\s*(?:or|and))\b|\byou\s*/\s*your\b|\byou\s*&|\bor\s+(?:anyone|any|your)\b|"
    r"\band\s+your\b|\byou\s+or\b"
)


_CLAUSE_RE = re.compile(
    r"\b(?:(?:are|do|will|would|have|can) you|which of the following applies to you|what is your "
    + _LEGAL_NOUN + r")\b"
)
# A first-person or certifying word: a statement the student would be swearing to, never his to pick.
_FIRST_PERSON_RE = re.compile(
    r"\b(?:i|me|my|mine|myself|certify|certifies|attest|attests|swear|acknowledge\w*|consent\w*|agree\w*)\b"
)
# What a leading statement may be about: the role, the company, or the law.
_STATEMENT_ANCHOR_RE = re.compile(
    r"\b(?:role|position|job|internship|opportunity|company|office|hq|headquarters|location|"
    r"we|our|complies|comply|compliance|export|law|laws|government|regulations?|responses|"
    r"information|technology|materials|eligibility|collaboration|requires?|on ?site|in person)\b"
)
_STATEMENT_SPLIT_RE = re.compile(r"(?<=[.?!:;])\s+")
_OF_FOR_ALLOWED = (
    r"you\b|your\b|the |this\b|that\b|a\b|an\b|our\b|work|employment|\d|"
    r"(?:us|u s|united states)\b"
)


def _sentences(raw: str) -> list[tuple[str, str]]:
    """The label's sentences as (plain lowercase words with apostrophes kept, the sentence as
    written)."""
    text = re.sub(r"\b(Inc|Ltd|Corp|Co)\.", r"\1", raw)  # an abbreviation's dot ends no sentence
    # "...in the U.S. Are you ..." : the dot ends the sentence when a question follows
    text = re.sub(r"\bU\.\s?S\.(?=\s+(?:Are|Do|Will|Would|Have|Can|Which|Does)\b)", "us.", text)
    text = re.sub(r"\b(?:u\.\s?s\.?|U\.\s?S\.?)(?=[\s,)]|$)", "us", text)
    out = []
    for part in _STATEMENT_SPLIT_RE.split(text):
        plain = " ".join(re.sub(r"[^a-z0-9']+", " ", part.casefold()).split())
        if plain:
            out.append((plain, part.strip()))
    return out


_QUESTION_START_RE = re.compile(
    r"^(?:does|do|is|are|was|were|will|would|can|could|should|has|have|had|did|what|which|who|how)\b"
)


def _is_question(plain: str, written: str) -> bool:
    return written.rstrip().endswith("?") or bool(_QUESTION_START_RE.match(plain))


# "you" acting on another party: the person named is someone else, even beside "U.S. person".
_ACTS_ON_OTHER_RE = re.compile(
    r"\byou(?: are| re| will| would| do| did)?\s+(?:currently\s+)?"
    r"(?:sponsor\w*|refer\w*|recommend\w*|supervis\w*|manag\w*|hir\w*|nominat\w*)\b"
    r"|\bsponsoring\s+(?:a|an|the)\b"
)
# A noun phrase other than the role, the company or the law as the subject of a statement.
_HIDDEN_PERSON_RE = re.compile(
    r"\b(?:hires?|interns?|workers?|individuals?|recipients?|nominees?|sponsored|"
    r"employees?|trainees?|contractors?|staff|personnel)\b"
)


def _about_someone_else(plain: str) -> bool:
    return bool(
        "'" in plain or _JOINT_RE.search(plain) or _ANOTHER_ONE.search(plain)
        or _ACTS_ON_OTHER_RE.search(plain)
        or re.search(r"\b(?:my|me|myself)\b", plain)
    )


_GENERIC_RULE_RE = re.compile(
    r"^(?:all (?:of the )?)?(?:applicants|candidates)\s+(?:must|should|are required to|are expected to)\s+"
)


def _own_statement(plain: str, written: str = "", before_question: bool = False) -> bool:
    """A declarative statement about the role, the company or the law, and about no one else:
    never a question and never one that names another person. A plural generic rule ("Applicants
    must be authorized to work in the U.S.") also counts when a question about the student
    follows it (`before_question`)."""
    if before_question and _GENERIC_RULE_RE.match(plain):
        rest = _GENERIC_RULE_RE.sub("", plain)
        return not (
            _is_question(plain, written) or _about_someone_else(rest) or _FIRST_PERSON_RE.search(rest)
            or _HIDDEN_PERSON_RE.search(rest)
        )
    if _is_question(plain, written) or _about_someone_else(plain) or _FIRST_PERSON_RE.search(plain):
        return False
    if _HIDDEN_PERSON_RE.search(plain):
        return False
    if not _STATEMENT_ANCHOR_RE.search(plain):
        return False
    return all(m.group(1) in _YOUR_OK or m.group(1) in {"responses", "response", "answers"}
               for m in re.finditer(r"\byour (\w+)", plain))


def own_legal_form(label: str, has_options: bool = False, company: str = "") -> bool:
    """Whether a legal or test-score label is in a form that asks about the applicant:
    (a) a bare heading of only legal or test words (plus optional, required, status, ?);
    (b) "your" directly followed by a legal noun; (c) a question whose subject is the student
    (Are/Do/Will/Would/Have/Can you, "which of the following applies to you", "What is your
    <legal noun>"), with context about the role, place, company or time allowed, and no other
    person or joint pairing in it; (d) leading statements before a (c) question, every one about
    the role, company or law; (e) a label made only of declarative (d) statements, answerable
    only when the field has options to pick from (`has_options`). Every sentence after a (c)
    question is itself a (c) question or a (d) statement. "for <Name>" is accepted only when the
    name is the posting's `company`."""
    raw = clean_label(label)
    low = re.sub(r"\((?:optional|required)\)|\brequired\b|\boptional\b|\*|\?", " ", raw.casefold())
    plain = " ".join(re.sub(r"[^a-z0-9']+", " ", low).split())
    words = plain.replace("'", "").split()
    if words and set(words) <= _HEADING_WORDS:  # (a)
        return True
    if re.fullmatch(r"your " + _LEGAL_NOUN, plain):  # (b)
        return True
    if "\u2019" in raw or _JOINT_RE.search(raw.casefold()):
        return False
    sentences = _sentences(raw)
    if not sentences:
        return False
    for index, (sentence, written) in enumerate(sentences):
        clause = _CLAUSE_RE.search(sentence)
        if clause is None:
            continue
        # (c) with (d): every sentence before this one, and the words before the clause, are statements.
        before = sentence[: clause.start()].strip(" ,")
        before = re.sub(r"\b(?:therefore|so|thus|and)$", "", before).strip(" ,")
        if not all(
            _own_statement(p, w, before_question=(i == index - 1 and not before))
            for i, (p, w) in enumerate(sentences[:index])
        ):
            return False
        if before and not _own_statement(before):
            return False
        if not _own_question(sentence[clause.start():], written, company):
            return False
        # whatever follows is another question about the student, or a statement
        for later, later_written in sentences[index + 1:]:
            if _CLAUSE_RE.search(later):
                if not _own_question(later, later_written, company):
                    return False
            elif not _own_statement(later, later_written):
                return False
        return True
    # (e) declarative statements only: a menu or radio the student picks one exact option of
    return has_options and all(_own_statement(p, w) for p, w in sentences)


_COMPANY_SUFFIX_RE = re.compile(r"\s+(?:inc|llc|ltd|corp|corporation|co)$")
_FOR_SPAN_RE = re.compile(
    r"\bfor\s+([A-Z].*?)(?=\s+(?:in|at|during|on|as|within|to|with|by|from|over|after|before|this|the)\b"
    r"|[?.:;!,]|$)"
)


def _company_norm(text: str) -> str:
    plain = " ".join(re.sub(r"[^a-z0-9]+", " ", str(text or "").casefold()).split())
    return _COMPANY_SUFFIX_RE.sub("", plain)


def _company_matches(name: str, company: str) -> bool:
    """Whether the whole span `name` (what follows "for") is exactly the posting's company,
    case and a trailing Inc or LLC aside."""
    a, b = _company_norm(name), _company_norm(company)
    return bool(a and b and a == b)


def _own_question(plain: str, raw: str, company: str = "") -> bool:
    """A (c) clause and what follows it: no possessive, other person or joint pairing, and no
    "for <Name>" that is not the posting's company."""
    for name in _FOR_SPAN_RE.findall(raw):
        name = name.strip()
        if re.match(r"(?:U\.?\s?S|United|The|This|Our|Your|You|A|An)\b", name):
            continue
        if not _company_matches(name, company):
            return False
        plain = plain.replace(" ".join(re.sub(r"[^a-z0-9']+", " ", name.casefold()).split()), "company")
    if _about_someone_else(plain) or _FIRST_PERSON_RE.search(plain):
        return False
    if re.search(r"\b(?:of|for|about)\s+(?!" + _OF_FOR_ALLOWED + r"|company\b)", plain):
        return False
    return all(m.group(1) in _YOUR_OK for m in re.finditer(r"\byour (\w+)", plain))


_OTHER_SECTION_RE = re.compile(
    r"\b(?:emergency|emergencia|emergencias|urgence|notfall\w*|contact person|roommates?|guardians?|"
    r"beneficiar(?:y|ies)|co-?signers?|cosigners?|guarantors?|households?|next of kin|dependents?|"
    r"child|children|sons?|daughters?|siblings?|partners?|spouses?|parents?|relatives?|"
    r"referrers?|referees?|references?|family|families|sponsors?|"
    r"husbands?|wife|wives|mothers?|fathers?|fiancee?s?|caregivers?|grandparents?|grandmothers?|"
    r"grandfathers?|uncles?|aunts?|cousins?|in-?laws?|step-?(?:parent|mother|father)s?|"
    r"conyuge|padres?|madres?|familiar(?:es)?|ehepartner\w*|eltern|conjoints?|conjointe)\b",
    re.I,
)


def section_is_other_person(section: str) -> bool:
    """Whether a group heading names someone other than the applicant."""
    plain = unicodedata.normalize("NFKD", str(section or ""))
    plain = "".join(c for c in plain if not unicodedata.combining(c))  # accents do not matter
    return bool(_OTHER_SECTION_RE.search(plain))


# Citizenship and export-control wordings (also provenance._ATTESTATION_RE): the student's own
# answer for ONE posting may settle these; no rule or other posting's answer ever does.
LEGAL_WORDING_RE = re.compile(
    r"citizen|nationalit|foreign national|\bnational of\b|permanent[ -]resident|green[ -]?card|"
    r"(?:u\.?\s?s\.?|united states)\s*-?\s*person|\bitar\b|\bear99\b|controlled technology|"
    r"export[ -](?:control|licen[cs]e|regulation|compliance|administration)",
    re.I,
)
# Keys the classifier names for the legal questions a per-job answer may settle.
LEGAL_JOB_KEYS = frozenset({"sponsorship", "work_authorization", "onsite_ok", "citizenship"})
_HELD_BACK_REASON = re.compile(r"held back\b.*|no answer from you stands behind it")


def is_legal_label(label: str) -> bool:
    """Whether the classifier names a legal key for this label, or it is a citizenship or
    export-control wording."""
    from jobhunt.apply_assist.keys import classify
    from jobhunt.apply_assist.schema import FieldSpec

    text = clean_label(label)
    if LEGAL_WORDING_RE.search(text):
        return True
    return classify(FieldSpec(selector="", kind="text", label=text)) in LEGAL_JOB_KEYS


def _job_blocker(blocker: str) -> tuple[str, str] | None:
    """(label, key or "") for a blocker a per-job answer may settle: the ones
    question_from_blocker reads, plus a field held back or left with no answer from the student."""
    parsed = question_from_blocker(blocker)
    if parsed is not None:
        return parsed
    text = " ".join(str(blocker).split())
    if text.lower().startswith("required field needs a human:"):
        body = text.split(":", 1)[1].strip()
        if body.endswith(")") and " (" in body:
            label, why = body[:-1].rsplit(" (", 1)
            if _HELD_BACK_REASON.fullmatch(why.strip()):
                return clean_label(label), ""
    found = re.fullmatch(r'honesty gate: no answer from you stands behind "(.+)" \(source: .*\); answer it yourself', text)
    if found:
        return clean_label(found.group(1)), ""
    return None


def job_question_from_blocker(blocker: str, has_options: bool = False, company: str = "") -> dict | None:
    """{id, label, norm, kind} when the student may answer this gate blocker for one posting:
    a question about the company or the posting that the classifier names nothing for, or a
    legal question (sponsorship, work authorization, on site, citizenship, export control),
    that is not a consent, an essay or a signature. Else None."""
    parsed = _job_blocker(blocker)
    if parsed is None:
        return None
    label, key = parsed
    if not norm_label(label) or is_clipped(label) or job_refusal(label, "", has_options, company):
        return None
    legal = key in LEGAL_JOB_KEYS or (not key and is_legal_label(label))
    if (key and not legal) or not (legal or is_company_dependent(label) or is_test_score_label(label)):
        return None
    return {"id": custom_key(label), "label": label, "norm": norm_label(label),
            "kind": kind_of(custom_key(label), label)}


def _essay_blocker(blocker: str, essays: dict) -> tuple[str, str] | None:
    """(label, "") for a "required field needs a human: LABEL (any reason)" blocker whose label is
    a long-text box the run recorded (item["essays"]); the reason does not matter, the label does."""
    text = " ".join(str(blocker).split())
    if not text.lower().startswith("required field needs a human:"):
        return None
    body = text.split(":", 1)[1].strip()
    if not body.endswith(")") or " (" not in body:
        return None
    label = clean_label(body[:-1].rsplit(" (", 1)[0])
    return (label, "") if norm_label(label) in essays else None


def job_questions_of(item: dict) -> list[dict]:
    """The questions one needs-you item may be answered for, as job_question_from_blocker, each
    with the form's own option texts when the run recorded them (item["options"], by norm). A
    multi-select the run recorded (item["multi"], norms) is also one: its options are what the
    student picks from, whatever the label asks, and "multi" is True on it."""
    recorded = item.get("options") if isinstance(item.get("options"), dict) else {}
    multi = {str(m) for m in item.get("multi") or []} if isinstance(item.get("multi"), list) else set()
    menus = {str(m) for m in item.get("menus") or []} if isinstance(item.get("menus"), list) else set()
    sections = item.get("sections") if isinstance(item.get("sections"), dict) else {}
    chains = item.get("section_chains") if isinstance(item.get("section_chains"), dict) else {}
    essays = item.get("essays") if isinstance(item.get("essays"), dict) else {}
    found: dict[str, dict] = {}
    for blocker in blockers_of(item):
        listed = _job_blocker(blocker) or _essay_blocker(blocker, essays)
        q = job_question_from_blocker(
            blocker, bool(listed and recorded.get(norm_label(listed[0]))), str(item.get("company") or "")
        )
        if listed is not None and norm_label(listed[0]) in essays:
            label = listed[0]
            if is_clipped(label) or job_refusal(label, "", False, str(item.get("company") or ""), essay=True):
                continue
            limit = essays.get(norm_label(label))
            q = {"id": custom_key(label), "label": label, "norm": norm_label(label), "kind": "essay",
                 "max": limit if isinstance(limit, int) and limit > 0 else 0}
        elif q is None:
            parsed = listed
            if parsed is None or norm_label(parsed[0]) not in multi:
                continue
            label = parsed[0]
            if not norm_label(label) or is_clipped(label) or job_refusal(label, "", True, str(item.get("company") or "")):
                continue
            q = {"id": custom_key(label), "label": label, "norm": norm_label(label), "kind": "text"}
        section = " ".join(str(sections.get(q["norm"]) or "").split())
        chain = " | ".join([section, *[str(h) for h in chains.get(q["norm"]) or []]])
        if q["norm"] in found or (
            section_is_other_person(chain) and (is_legal_label(q["label"]) or is_test_score_label(q["label"]))
        ):
            continue
        q["section"] = section
        opts = recorded.get(q["norm"])
        q["options"] = [str(o) for o in opts][:_MAX_OPTIONS] if isinstance(opts, list) else []
        q["multi"] = q["norm"] in multi and bool(q["options"])
        q["menu"] = q["norm"] in menus and bool(q["options"])  # the form's own menu, read by the scan
        if q["options"]:
            q["kind"] = "choice"
        found[q["norm"]] = q
    return list(found.values())
