"""The unattended lane's allowlist: a label may be answered unattended only when a
whole-question rule recognizes the full question as asking about the applicant.

keys.classify() names a key from a keyword or substring, which says what kind of value
is asked, never whose ("What is the job title of the person who told you about this
role?" holds "title"). A denylist of other-person wording (keys.asks_about_someone_else)
can only ever be a second layer: wording about someone else that avoids its terms would
still be answered. So the unattended lane (solve.resolve with autoapply=True) also asks
`classify_whole`, and a key whose label no rule below recognizes whole is left for the
student ("needs you"). The press-Send / fill-only lane, where a person reads the page
before anything is sent, keeps the keyword answer.

Two kinds of rule, both matched against the whole normalized question, never a part:

- a short field label (name, email, phone, school, GPA ...) is matched by anchored regexes;
- a question (sponsorship, work authorization, relocate, how did you hear, notice period ...)
  is matched as a bag of words: every word must be vocabulary for that key, the company's
  own name, or part of a short place/tail phrase after a preposition, and no word may name
  another person or a past job.

Any word nothing recognizes holds the label back. That is the point: it fails closed.
"""

from __future__ import annotations

import re

from . import keys as K
from .schema import FieldSpec

# ---------------------------------------------------------------------------- normalizing

_MARKERS_RE = re.compile(r"[*✱†]")
_SAFE_ASIDE_WORDS = frozenset(
    "required optional if applicable available any select one all that apply city state country "
    "us u s mm dd yyyy yy format eg e g ie i e for example such as 4 0 scale out of gpa self"
    " different needed please yes no".split()
)
_EXAMPLE_ASIDE_RE = re.compile(r"^\s*(?:e\.?\s?g\.?|i\.?\s?e\.?|for example|such as|eg)\b", re.I)
_ASIDE_RE = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")
_FILLER_RE = re.compile(r"\b(?:please|your|my|the|a|an)\b")
_SENTENCE_RE = re.compile(r"(?<=[.?!])\s+")
# Widget text a form renders under a label (a location box, a resume uploader). Only
# lines that are exactly this are dropped; any other extra line stays in the label, so
# the label no longer matches whole.
_BOILERPLATE_LINE_RE = re.compile(
    r"^(?:select\s*(?:\.\.\.|…)?|loading\.*|no location found\b.*|attach\s+resume/?cv|"
    r"couldn['’]t auto-read resume\.?|analyzing resume\.*|success!?|upload file|type here\.*)$",
    re.I,
)


def _drop_asides(text: str, *, examples: bool) -> str:
    """Remove (...) asides that only qualify the question (required, optional, if
    available, select one). An example aside ("e.g. ...") goes too, but only for a
    question, and only after the person-word check has read it (see _question_ok). An
    aside that says anything else stays, so the label no longer matches whole."""

    def _sub(match: re.Match[str]) -> str:
        inner = match.group(1) if match.group(1) is not None else match.group(2)
        if examples and _EXAMPLE_ASIDE_RE.match(inner):
            return " "
        words = re.findall(r"[a-z0-9]+", inner.lower())
        return " " if all(word in _SAFE_ASIDE_WORDS for word in words) else match.group(0)

    previous = None
    while previous != text:
        previous, text = text, _ASIDE_RE.sub(_sub, text)
    return text


def _squash(text: str) -> str:
    text = text.lower().replace("’", "'").replace("in-person", "inperson").replace("in person", "inperson").replace("m&a", "mna").replace("m & a", "mna")
    text = re.sub(r"\b(\w+)'s\b", r"\1 s", text)
    text = re.sub(r"[^a-z0-9]+", " ", text.replace("e-mail", "email"))
    text = _FILLER_RE.sub(" ", text)
    text = re.sub(r"\b(?:required|optional|if applicable|if available|if any)\s*$", " ", text.strip())
    return " ".join(text.split())


_ABBREVIATIONS = ("u.s.", "u.k.", "e.g.", "i.e.", "etc.", "vs.", "inc.", "ltd.", "llc.", "mr.", "ms.", "dr.")


def _protect(text: str) -> str:
    """Take the full stop out of an abbreviation so it does not end a sentence."""
    for abbreviation in _ABBREVIATIONS:
        text = re.sub(re.escape(abbreviation), abbreviation.replace(".", ""), text, flags=re.I)
    return text


def _lines(label: str) -> str:
    lines = [line.strip() for line in (label or "").strip().split("\n") if line.strip()]
    kept = lines[:1] + [line for line in lines[1:] if not _BOILERPLATE_LINE_RE.match(line)]
    return _protect(" ".join(kept))


def normalize(label: str) -> str:
    """The whole label, lowercased, with required markers, safe asides, "please",
    "your", articles and punctuation removed. Nothing else is dropped: a short field's
    label that says more than its name does not match."""
    text = _MARKERS_RE.sub(" ", _lines(label))
    return _squash(_drop_asides(text, examples=False))


def asking_sentence(label: str) -> str:
    """The raw (un-normalized) sentence that asks, for reading capitalization."""
    text = _drop_asides(_MARKERS_RE.sub(" ", _lines(label)), examples=True)
    sentences = [part for part in _SENTENCE_RE.split(text.strip()) if part.strip()]
    if len(sentences) > 1:
        asking = [part for part in sentences if part.rstrip().endswith("?")]
        text = (asking or sentences[-1:])[0]
    return text


def normalize_question(label: str) -> tuple[str, str]:
    """(the sentence that asks, everything the label says). A question's preamble is
    ignored for matching its shape, but never for the person-word check, and an e.g.
    aside is read there too."""
    text = _MARKERS_RE.sub(" ", _lines(label))
    everything = _squash(text)
    text = _drop_asides(text, examples=True)
    sentences = [part for part in _SENTENCE_RE.split(text.strip()) if part.strip()]
    if len(sentences) > 1:
        asking = [part for part in sentences if part.rstrip().endswith("?")]
        text = (asking or sentences[-1:])[0]
    return _squash(text), everything


# ---------------------------------------------------------------------------- short labels

_LEAD = (
    r"(?:(?:what|which)(?: is| are| was| s)?|enter|provide|share|give|list|type|input|add|confirm|"
    r"tell us|let us know|state|select|choose|full|enter full|indicate|specify)\s+"
)
_NAME_MODS = r"(?:(?:legal|preferred|full|current|home|personal|primary|mobile|cell|contact|work|business|best|main)\s+)*"
_AND = r"(?:and|or|&|/)?"
_TRAIL = r"(?:\s+(?:here|below|if different|if available|if any|if applicable))?"


def _wrap(body: str) -> re.Pattern[str]:
    return re.compile(rf"(?:{_LEAD})*{body}{_TRAIL}")


_SCHOOL = r"(?:school|university|college|institution)"
_PROFILE_NOUNS = r"(?:profile|url|link|page|account|handle|profile url|profile link|username)"

_SHORT: dict[str, list[re.Pattern[str]]] = {
    "first_name": [
        _wrap(rf"{_NAME_MODS}(?:first|given)(?: name)?(?: first name)?(?: not (?:preferred name|nickname|preferred first name))?")
    ],
    "last_name": [_wrap(rf"{_NAME_MODS}(?:last|family|sur)\s?name")],
    "full_name": [
        _wrap(rf"{_NAME_MODS}name"),
        _wrap(rf"{_NAME_MODS}(?:first|given) {_AND} (?:last|family) name"),
        _wrap(rf"{_NAME_MODS}(?:first|given) name {_AND} (?:last|family) name"),
        _wrap(rf"{_NAME_MODS}first last(?: name)?"),
        _wrap(r"legal name(?: if different than above)?"),
        _wrap(rf"{_NAME_MODS}full legal name(?: as it appears on (?:government )?id)?"),
    ],
    "preferred_name": [
        _wrap(
            r"(?:preferred|nick|chosen|goes by)\s*(?:first |first and last |first last )?(?:name|name or nickname)?"
            r"(?: what would you like us to call you)?"
        ),
        _wrap(r"nickname"),
        _wrap(r"what would you like us to call you"),
    ],
    "email": [_wrap(rf"{_NAME_MODS}email(?: address)?")],
    "phone": [
        _wrap(
            rf"{_NAME_MODS}(?:phone|telephone|mobile|cell|cellphone|mobile phone|cell phone)"
            r"(?: number| no| contact)?(?: with country code)?"
        ),
        _wrap(r"phone number with country code"),
        _wrap(r"contact number"),
    ],
    "linkedin": [_wrap(rf"linkedin(?: {_PROFILE_NOUNS})*(?: url)?(?: (?:or|and) (?:website|portfolio))?"), _wrap(r"link to linkedin profile")],
    "github": [_wrap(rf"(?:website or )?github(?: {_PROFILE_NOUNS})*(?: url)?")],
    "website": [
        _wrap(
            r"(?:personal |portfolio |other |professional )*"
            r"(?:website|web site|site|portfolio|homepage|blog)(?: (?:url|link|address))?"
            r"(?: (?:or |and )?(?:portfolio|website|blog)(?: (?:url|link))?)?"
        ),
    ],
    "school": [
        _wrap(
            rf"(?:(?:current|most recent|recent|highest)\s+)?{_SCHOOL}(?: (?:or|and) {_SCHOOL})?"
            r"(?: (?:name|attended|attending|currently attending|you attended))?"
        ),
        _wrap(rf"(?:name of )?{_SCHOOL}(?: name)?"),
        _wrap(rf"(?:what|which) {_SCHOOL} (?:did you attend|do you attend|do you go to|are you attending|are you at|did you graduate from|did you go to)"),
        _wrap(rf"{_SCHOOL} (?:you attended|you attend|you graduated from|you are attending|you go to)"),
        _wrap(rf"education {_SCHOOL}"),
        _wrap(rf"(?:what|which) {_SCHOOL} are you (?:currently )?(?:attending|enrolled (?:in|at)|at)"),
    ],
    "degree": [
        _wrap(
            r"(?:(?:highest|current|most recent|expected)\s+)?(?:degree|degree type|degree level|degree obtained|"
            r"level of education|education level|highest level of education|degree or certification|"
            r"degree you are pursuing|degree pursuing|highest degree completed|degree completed)"
        ),
        _wrap(r"(?:what|which) degree (?:are you pursuing|do you hold|did you earn|have you earned|do you have)"),
    ],
    "field_of_study": [
        _wrap(
            r"(?:(?:college|university|undergraduate|primary|main|current|field of)\s+)*"
            r"(?:major|field of study|discipline|area of study|concentration|course of study|major field of study|"
            r"major or field of study|major field|major minor)"
        ),
        _wrap(r"(?:what|which) (?:was|is) major(?: field of study)?"),
        _wrap(r"what (?:did you|do you) (?:study|major in)"),
        _wrap(r"(?:what )?field (?:of study )?(?:did you|do you) (?:study|major in)"),
    ],
    "gpa": [
        _wrap(
            r"(?:(?:cumulative|overall|current|college|university|undergraduate|undergrad|graduate|grad|masters?|"
            r"master s|mba|phd|doctorate|doctoral|major|weighted|unweighted|final|most recent)\s+)*"
            r"(?:gpa|grade point average)(?: in major)?(?: undergraduate| graduate)?"
            r"(?: (?:convert gpa to 4 0 scale|convert to 4 0 scale|on 4 0 scale|out of (?:4 0|5 0|4|5|100)|"
            r"on scale|scale|4 0|5 0|percent|percentage))?"
        ),
        _wrap(r"(?:what is|what s)\s+(?:gpa|grade point average)"),
        _wrap(r"specify overall average grade(?: gpa)? for last current degree"),
    ],
    "location": [
        _wrap(
            r"(?:(?:current|present|home|primary|city of)\s+)*"
            r"(?:location|city|city state|city and state|city state country|city and country|town|residence|"
            r"city of residence|location city|place of residence|current city|city location)"
        ),
        _wrap(r"where (?:do you|are you|did you) (?:currently |now |presently )?(?:live|located|based|residing|reside)"),
        _wrap(r"where are you (?:currently )?(?:located|based)(?: now)?"),
    ],
    "country": [
        _wrap(r"(?:(?:current|home)\s+)?country(?: of residence| region| or region| location)?"),
        _wrap(r"(?:what|which) country (?:are you|do you) (?:based|located|reside|live|residing|living)(?: in)?"),
    ],
    "current_company": [
        _wrap(
            r"(?:(?:current|present|latest|most recent|current or most recent|current most recent|"
            r"current or latest)\s+)+(?:company|employer|organization|organisation|company name|employer name)"
            r"(?: name)?"
        ),
    ],
    "current_title": [
        _wrap(
            r"(?:(?:current|present|latest|most recent|current or most recent|current most recent|"
            r"current or latest)\s+)+(?:job title|title|position title)"
        ),
        _wrap(r"(?:job title|position title)"),
        _wrap(
            r"(?:current|present|latest|most recent|current or most recent|current most recent|"
            r"current or latest)\s+(?:position|role|job)"
        ),
    ],
    "address_street": [
        _wrap(r"(?:street|street address|address|address line 1|address 1|mailing address|home address|primary residence address|residence address|current address)")
    ],
    "address_city": [_wrap(r"(?:city|town|city town)")],
    "address_state": [_wrap(r"(?:state|state province|province|state or province|state region)")],
    "address_zip": [_wrap(r"(?:zip|zip code|postal code|zip postal code|postcode|zip or postal code)")],
    "resume": [
        _wrap(
            r"(?:attach |upload |attach or upload )?(?:resume|cv|resume cv|cv resume|curriculum vitae|"
            r"resume or cv|cv or resume)(?: (?:file|upload|document))?"
        ),
        re.compile(r"attach"),
    ],
    "cover_letter": [
        _wrap(r"(?:attach |upload )?cover letter(?: (?:file|upload|document))?"),
    ],
}

# ---------------------------------------------------------------------------- questions

# Words that put someone or something other than the applicant (or the applicant's
# present) into the question. Any one of them, anywhere in the label, holds a question
# label back.
_OTHERS = frozenset(
    """
    he she they them their his her hers him who whom whose someone anyone everyone person people
    persons individual contact contacts representative representatives recruiter recruiters
    interviewer interviewers hiring employee employees colleague colleagues coworker coworkers
    manager managers boss bosses director supervisor supervisors lead leader head ceo founder
    founders team teammate teammates partner partners spouse husband wife friend friends relative
    relatives family parent parents mother father child children kid kids son daughter sibling
    brother sister guardian candidate candidates applicant applicants referrer referral referrals
    referred referee reference references recommender mentor mentors other others another
    previous prior past former last earlier old ex emergency roommate dependents dependent proxy
    reports colleague tenant landlord lease
    """.split()
)

# Words an applicant's own question may use whatever it is about.
_COMMON = frozenset(
    """
    are is am was were do does did have has had will would can could should may might must be being been
    you i we us now or and at any point time in the future currently ever presently still not no yes
    this that these those it its to for of with by on per as if when where which what how why so
    our from out into up one all each every than more less least most only also both either
    role job position opportunity company organization work working worked employment employed
    full part s re ll ve d t current many much long within near across around previously inperson
    stated internship intern duration during entire entirely continue renew hq hours description dates
    """.split()
)

# Places a question may name besides the posting's own (its company and its location, which
# the caller passes in). A closed list: a word nothing recognizes holds the label back.
_PLACES = frozenset(
    """
    united states usa u s america american canada canadian uk united kingdom britain england
    scotland wales ireland mexico germany france spain italy netherlands europe european union eu
    india australia singapore japan brazil israel emea apac latam north south east west remote
    state states province city metro area region country countries territory worldwide
    alabama alaska arizona arkansas california colorado connecticut delaware florida georgia hawaii
    idaho illinois indiana iowa kansas kentucky louisiana maine maryland massachusetts michigan
    minnesota mississippi missouri montana nebraska nevada new hampshire jersey york carolina
    dakota ohio oklahoma oregon pennsylvania rhode island tennessee texas utah vermont virginia
    washington wisconsin wyoming dc ca ny atlanta austin boston chicago denver seattle portland nyc sf
    francisco bay san los angeles diego jose miami dallas houston toronto london berlin dublin
    paris amsterdam sydney bangalore tokyo downtown
    """.split()
)

# A key about the applicant's own history may use these words of _OTHERS as the question.
_OTHERS_OK: dict[str, frozenset[str]] = {
    "years_experience": frozenset({"previous", "prior", "past"}),
    "government_employment": frozenset({"former", "previous", "prior", "past", "employee", "employees"}),
    "military_service": frozenset({"former", "previous", "prior", "past"}),
    "employment_status": frozenset({"previous", "prior", "past"}),
}

_VOCAB: dict[str, frozenset[str]] = {}


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_VOCAB["sponsorship"] = _words(
    """require requires required requirement need needs needed sponsorship sponsor sponsors sponsored visa
    visas immigration petition status case benefit related transfer extend maintain obtain retain remain
    eligibility authorization authorisation order commence sign support h 1b tn ead opt cpt stem permit
    permits legally lawfully legal work location located based reside live later sometime permanent
    permanently temporary new existing additional possible forward moving employ employer allow type
    free h1b f1 j1 o1 e3 l1 cpt etc
    """
)
_VOCAB["work_authorization"] = _words(
    """authorized authorised eligible permitted legally lawfully legal right authorization authorisation
    without sponsorship pass visa status located based reside residing live applying applied apply
    employer anywhere permanent permanently resident citizen permit immigration confirm anticipate
    possible timelines obligations need
    """
)
_VOCAB["sponsorship"] = _VOCAB["sponsorship"] | _VOCAB["work_authorization"]
_VOCAB["work_authorization"] = _VOCAB["sponsorship"]
_VOCAB["willing_to_relocate"] = _words(
    """willing able open relocate relocating relocation move moving plan intend commute commuting
    distance reside residing live living based located specified location office offices designated
    post requirement meet attendance within commutable remote hybrid onsite site local local
    excited
    """
)
_VOCAB["onsite_ok"] = _words(
    """able willing open comfortable commit committing come coming attend attending go going join
    office offices onsite site person hybrid days day week weeks three two four five six seven 2x 3x
    4x anchor monday mondays tuesday tuesdays wednesday wednesdays thursday thursdays friday fridays
    times location located based excited listed commute commuting available alignment model
    percent be able in confirm
    """
)
_VOCAB["how_heard"] = _words(
    """hear heard learn learned find found discover discovered come know source tell how where first
    initially about opportunity job posting role position company
    """
)
_VOCAB["salary_expectation"] = _words(
    """salary salaries compensation expectations expectation desired desire expected range pay base bonus
    target total annual annually yearly hourly monthly hour hr usd digits only single number commas
    rate amount expect looking ensure aligned share tell provide state enter
    """
)
_VOCAB["bonus_expectation"] = _words(
    """bonus desired desire expected expectation expectations target annual annually equity share tell
    provide state enter
    """
)
_VOCAB["start_date"] = _words(
    """start starting begin beginning join joining date day available availability availabilities earliest
    possible soonest able new expected anticipated desired preferred potential proposed internship
    intern co op term semester summer fall spring winter mm dd yyyy
    """
)
_VOCAB["notice_period"] = _words(
    """notice period length duration official required standard weeks days months resignation define
    defines upon signing offer letter new start serving serve give employer
    """
)
_VOCAB["years_experience"] = _words(
    """years year experience professional relevant total industry related hands on
    """
)
_VOCAB["years_since_graduation"] = _words(
    """years year since graduated graduation graduate degree ago after post experience time
    """
)
_VOCAB["years_ma_experience"] = _words(
    """years year experience mna mergers acquisitions professional relevant have had
    """
)
_VOCAB["military_service"] = _words("""served military armed forces service veteran serve duty active reserve""")
_VOCAB["defense_work"] = _words(
    """defense department security clearance clearances hold held active level secret top government
    classified dod federal contractor contract programs program support military able willing
    """
)
_VOCAB["government_employment"] = _words(
    """government governmental federal state local public sector agency united states civil service
    official officials employee
    """
)
_VOCAB["camera_on"] = _words(
    """camera video cameras confirm keep turned during interview interviews able willing comfortable
    entire duration
    """
)
_VOCAB["employment_status"] = _words(
    """unemployed student enrolled status graduating graduate time
    """
)
_VOCAB["desired_job_type"] = _words(
    """type types kind seeking looking interested time internship intern contract contractor permanent
    temporary co op coop roles desired preferred prefer
    """
)
_VOCAB["sponsorship_type"] = _words(
    """type kind sponsorship visa sponsor require required need needed needs which describe specify indicate
    """
)

_ASIDE_OTHERS_OK: dict[str, frozenset[str]] = {
    # "How did you hear about us? (e.g. LinkedIn, Friend, Employee referral)" lists answers.
    "how_heard": frozenset(
        "friend friends referral referrals referred employee employees colleague colleagues recruiter "
        "recruiters family other others someone".split()
    ),
}

# Keys whose question is "do you have N years of <anything>": the topic is open class, so
# only the opener and the people check read the rest.
_OPEN_TOPIC_KEYS = frozenset({"years_experience"})
_YEARS_LABEL = re.compile(r"(?:(?:total|relevant|professional)\s+)*years(?: of)?(?: (?:total|relevant|professional|work|industry))* experience")
_OPEN_TOPIC_OPENER = re.compile(r"^(?:do you have|have you (?:got|had)|how many|are you at least)\b")

# Whole-sentence wordings a question key's bag of words cannot read (a word nothing
# recognizes, a long tail). Each is matched against the whole normalized asking sentence,
# nothing before or after it, and the other-person check below still applies. Add a wording
# only when it asks about the applicant and the stored key already answers it.
_QUESTION_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "start_date": (
        re.compile(r"(?:what is )?(?:ideal|target|preferred|desired) start date(?: in office)?"),
    ),
}


def _anchored_ok(key: str, text: str, everything: str) -> bool:
    patterns = _QUESTION_PATTERNS.get(key)
    if not patterns or not any(pattern.fullmatch(text) for pattern in patterns):
        return False
    words = text.split()
    checked = text if ("you" in words or "i" in words) else everything
    return not any(word in _OTHERS for word in checked.split())


# Long question keys whose key term must be present.
_MUST: dict[str, re.Pattern[str]] = {
    "sponsorship": re.compile(r"sponsor|immigration|visa"),
    "work_authorization": re.compile(r"authori[sz]|eligible|permitted|right to work|legally"),
    "willing_to_relocate": re.compile(r"relocat|commut|reside|\blive\b|based|located"),
    "onsite_ok": re.compile(r"office|onsite|on site|inperson|hybrid|attend"),
    "how_heard": re.compile(r"\bhear|heard|learn|find|found|source|discover"),
    "salary_expectation": re.compile(r"salary|compensation|pay\b"),
    "bonus_expectation": re.compile(r"bonus"),
    "start_date": re.compile(r"start|begin|join|available|availability"),
    "notice_period": re.compile(r"notice"),
    "years_experience": re.compile(r"years?\b"),
    "years_since_graduation": re.compile(r"graduat"),
    "years_ma_experience": re.compile(r"\bmna\b|mergers"),
    "military_service": re.compile(r"military|armed forces|veteran|served"),
    "defense_work": re.compile(r"defense|clearance|classified"),
    "government_employment": re.compile(r"government|federal"),
    "camera_on": re.compile(r"camera|video"),
    "employment_status": re.compile(r"employ|student|enrolled"),
    "desired_job_type": re.compile(r"full time|part time|intern|contract|permanent|co op|type"),
    "sponsorship_type": re.compile(r"sponsor|visa"),
}
_PROPER_MAX = 4


def _proper_nouns(sentence: str) -> frozenset[str]:
    """Capitalized words after the first one: a company, city or program name. The one
    thing that lets a word outside a key's vocabulary through, and only while the
    question speaks to "you"."""
    words = re.findall(r"[A-Za-z0-9&'’.-]+", sentence)
    found = {
        re.sub(r"[^a-z0-9]", "", word.lower())
        for word in words[1:]
        if word[:1].isupper() or word.isupper()
    }
    return frozenset(found) - {""}


def _question_ok(
    key: str, text: str, everything: str, company: str | None, places: str, sentence: str = ""
) -> bool:
    """`text` is the sentence that asks, `everything` the whole label (preamble and
    e.g. asides included). Every word of the asking sentence is vocabulary for the key,
    the posting's company or place, a place name, or a capitalized proper noun in a
    question that speaks to "you"; no word of the whole label names another person or a
    past job."""
    must = _MUST.get(key)
    if must is None or not must.search(text):
        return False
    words = text.split()
    if not words or len(words) > 60:
        return False
    others_ok = _OTHERS_OK.get(key, frozenset())
    aside_ok = _ASIDE_OTHERS_OK.get(key, frozenset()) - frozenset(words)
    # A sentence that speaks to "you" (or "I") is a whole question on its own: posting prose
    # before it ("Employees in the NYC area ...") is not read. An elliptical one ("Email
    # address?") takes its subject from what came before, so everything is read.
    checked = text if ("you" in words or "i" in words) else everything
    if any(word in _OTHERS and word not in others_ok and word not in aside_ok for word in checked.split()):
        return False
    if key in _OPEN_TOPIC_KEYS:
        if _YEARS_LABEL.fullmatch(text):
            return True
        return bool(_OPEN_TOPIC_OPENER.match(text)) and "you" in words
    known = (
        _COMMON
        | _VOCAB.get(key, frozenset())
        | _PLACES
        | others_ok
        | frozenset(re.findall(r"[a-z0-9]+", f"{company or ''} {places or ''}".lower()))
    )
    unknown = [word for word in words if word not in known and not word.isdigit()]
    if not unknown:
        return True
    if "you" not in words and "i" not in words:
        return False
    proper = _proper_nouns(sentence)
    return len(unknown) <= _PROPER_MAX and all(word in proper for word in unknown)


# ---------------------------------------------------------------------------- the flag

_EXEMPT_KEYS = K.SENSITIVE_KEYS | K.POSTING_DERIVED_KEYS


def is_whole_question(
    field: FieldSpec, key: str | None, company: str | None = None, places: str = ""
) -> bool:
    """True when `key` names a label that a whole-question rule recognizes as asking
    about the applicant. The browser's own autocomplete attribute, a demographic
    question (the lane declines it for the student, whoever it is about) and a
    posting-decided key (the answer comes from the posting; keys.py anchors its
    wording) need no rule here. `company` and `places` (the posting's own location
    words) are the only names a question may add to a key's vocabulary."""
    if key is None:
        return False
    autocomplete = (field.autocomplete or "").strip().lower()
    if autocomplete and K.AUTOCOMPLETE_MAP.get(autocomplete) == key:
        return True
    if key in _EXEMPT_KEYS:
        return True
    label = field.label if (field.label or "").strip() else field.placeholder
    patterns = _SHORT.get(key)
    if patterns is not None:
        text = normalize(label)
        return bool(text) and any(pattern.fullmatch(text) for pattern in patterns)
    text, everything = normalize_question(label)
    if text and _anchored_ok(key, text, everything):
        return True
    return bool(text) and _question_ok(key, text, everything, company, places, asking_sentence(label))


def classify_whole(field: FieldSpec, company: str | None = None) -> tuple[str | None, bool]:
    """(classify(field, company), whether a whole-question rule recognizes the label).
    The unattended lane fills only when the second is True."""
    key = K.classify(field, company)
    return key, is_whole_question(field, key, company)
