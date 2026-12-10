"""Independent oracle for the form corpus (tests/fixtures/forms).

It decides, from a saved form page and a fixed student profile alone, whether the form
should be SUBMITTED (every required field can be answered from what the student gave the
tool) or PARKED (at least one required field cannot). It imports nothing from `jobhunt`:
a judge that shared code with the engine would share its mistakes.

The rule is deliberately plain and strict: a required field is answerable only when its
label matches one of the whitelisted questions below. Everything else (essays, "current
company", custom dropdowns, consent boxes, unusual questions) parks the form.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

# The fake student's profile. The harness stores exactly these answers; the oracle's
# whitelist below is the set of questions these answers can settle.
PROFILE = {
    "first_name": "Taylor",
    "last_name": "Morgan",
    "full_name": "Taylor Morgan",
    "email": "taylor.morgan@example.com",
    "phone": "4045550123",
    "location": "Atlanta, GA",
    "country": "United States",
    "linkedin": "https://www.linkedin.com/in/taylor-morgan-example",
    "github": "https://github.com/taylor-morgan-example",
    "website": "https://taylormorgan.example.com",
    "how_heard": "Company website",
    "current_company": "Georgia Institute of Technology",
    "current_title": "Student",
    "work_authorization": "Yes",
    "sponsorship": "No",
}

# What a student who has also answered the standard questions would have stored (the example
# persona's own values, made up here). The harness stores these only for the "answered" run.
STANDARD_ANSWERS = {
    "onsite_ok": "Yes",
    "willing_to_relocate": "Yes",
    "salary_expectation": "70000",
    "notice_period": "2 weeks",
    "start_date": "June 1, 2027",
}

_VOID = {"input", "br", "hr", "meta", "link", "img", "area", "base", "col", "embed", "source", "wbr"}


class Node:
    def __init__(self, tag: str, attrs: dict[str, str], parent: "Node | None") -> None:
        self.tag = tag
        self.attrs = attrs
        self.parent = parent
        self.children: list[Node | str] = []

    def text(self) -> str:
        parts: list[str] = []
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            elif child.tag not in ("script", "style", "select", "textarea"):
                parts.append(child.text())
        return " ".join(" ".join(parts).split())

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.walk()


class _Builder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("root", {}, None)
        self.cur = self.root

    def handle_starttag(self, tag, attrs):
        node = Node(tag, {k: (v or "") for k, v in attrs}, self.cur)
        self.cur.children.append(node)
        if tag not in _VOID:
            self.cur = node

    def handle_startendtag(self, tag, attrs):
        self.cur.children.append(Node(tag, {k: (v or "") for k, v in attrs}, self.cur))

    def handle_endtag(self, tag):
        node = self.cur
        while node is not self.root and node.tag != tag:
            node = node.parent  # type: ignore[assignment]
        if node is not self.root:
            self.cur = node.parent  # type: ignore[assignment]

    def handle_data(self, data):
        self.cur.children.append(data)


def parse(html: str) -> Node:
    builder = _Builder()
    builder.feed(html)
    return builder.root


def _clean(text: str) -> str:
    return " ".join(text.replace("*", " ").replace("✱", " ").split())


def _root_of(node: Node) -> Node:
    while node.parent is not None:
        node = node.parent
    return node


def _labels_for(node: Node) -> dict[str, list[str]]:
    """`for=` -> label texts, built once per page (label elements carry no id)."""
    root = _root_of(node)
    cached = getattr(root, "_for_map", None)
    if cached is None:
        cached = {}
        for other in root.walk():
            if other.tag == "label" and other.attrs.get("for"):
                cached.setdefault(other.attrs["for"], []).append(other.text())
        root._for_map = cached  # type: ignore[attr-defined]
    return cached


def _label_text(node: Node, by_id: dict[str, Node]) -> str:
    """The question a control asks, from the page's own markup."""
    texts: list[str] = []
    if node.attrs.get("aria-label"):
        texts.append(node.attrs["aria-label"])
    for ident in node.attrs.get("aria-labelledby", "").split():
        if ident in by_id:
            texts.append(by_id[ident].text())
    own_id = node.attrs.get("id", "")
    is_group = node.tag == "input" and node.attrs.get("type", "").lower() in ("radio", "checkbox")
    if own_id and not is_group:
        texts.extend(_labels_for(node).get(own_id, []))
    own_name = node.attrs.get("name", "")
    if is_group and own_name:
        for key, found_texts in _labels_for(node).items():
            if own_name == key or own_name.endswith("_" + key):
                texts.extend(found_texts)
    parent = node.parent
    group = node.tag == "input" and node.attrs.get("type", "").lower() in ("radio", "checkbox")
    while parent is not None and not texts and not group:
        if parent.tag == "label":
            texts.append(parent.text())
            break
        if parent.tag == "fieldset":
            for child in parent.children:
                if isinstance(child, Node) and child.tag == "legend":
                    texts.append(child.text())
            if texts:
                break
        parent = parent.parent
    if not texts:
        # A group question: the nearest earlier text in an ancestor block.
        texts = []
        parent = node.parent
        for _ in range(6):
            if parent is None:
                break
            for child in parent.children:
                if child is node:
                    break
                if isinstance(child, Node) and child.tag in ("label", "legend", "div", "span", "p"):
                    if child.text() and not any(isinstance(g, Node) and g.tag in ("input", "select", "textarea") for g in child.walk() if g is not child):
                        texts.append(child.text())
            if texts:
                break
            parent = parent.parent
    if not texts:
        texts.append(node.attrs.get("placeholder", "") or node.attrs.get("name", ""))
    return _clean(texts[0]) if texts else ""


def _class_required(node: Node) -> bool:
    """Ashby marks a required question with a `_required_` class on the label that names it
    (for= the control's id, or its name; radio names are prefixed by a form uuid)."""
    root = _root_of(node)
    cached = getattr(root, "_req_for", None)
    if cached is None:
        cached = {
            other.attrs["for"]
            for other in root.walk()
            if other.tag == "label" and other.attrs.get("for") and "_required_" in other.attrs.get("class", "")
        }
        root._req_for = cached  # type: ignore[attr-defined]
    ident, name = node.attrs.get("id", ""), node.attrs.get("name", "")
    return bool(
        (ident and ident in cached)
        or (name and name in cached)
        or (name and any(name.endswith("_" + key) for key in cached))
    )


def _is_required(node: Node, label_raw: str) -> bool:
    attrs = node.attrs
    return (
        _class_required(node)
        or
        "required" in attrs
        or attrs.get("aria-required", "").lower() == "true"
        or "*" in label_raw
        or "(required)" in label_raw.lower()
    )


def required_fields(html: str) -> list[dict]:
    """Every required question on the page: {label, kind, options}."""
    root = parse(html)
    by_id = {n.attrs["id"]: n for n in root.walk() if n.attrs.get("id")}
    found: dict[str, dict] = {}
    for node in root.walk():
        if node.tag not in ("input", "select", "textarea"):
            continue
        kind = node.attrs.get("type", "text").lower() if node.tag == "input" else node.tag
        if kind in ("hidden", "submit", "button", "image", "reset"):
            continue
        # label text including the required star, for detection only
        raw = node.attrs.get("aria-label", "")
        ident = node.attrs.get("id", "")
        raw += " " + " ".join(_labels_for(node).get(ident, [])) if ident else ""
        parent = node.parent
        while parent is not None:
            if parent.tag == "label":
                raw += " " + parent.text()
                break
            parent = parent.parent
        label = _label_text(node, by_id)
        # a legend star marks a required group
        group_raw = ""
        p = node.parent
        while p is not None:
            if p.tag == "fieldset":
                group_raw = " ".join(c.text() for c in p.children if isinstance(c, Node) and c.tag == "legend")
                break
            p = p.parent
        if not _is_required(node, raw + " " + group_raw):
            continue
        options: list[str] = []
        if node.tag == "select":
            options = [c.text() for c in node.walk() if c.tag == "option" and c.text()]
        key = node.attrs.get("name") or ident or label
        if kind in ("radio", "checkbox") and node.attrs.get("name"):
            key = kind + ":" + node.attrs["name"]
        entry = found.setdefault(key, {"label": label, "kind": kind, "options": options})
        if kind in ("radio", "checkbox"):
            entry["options"].append(node.attrs.get("value", ""))
    return list(found.values())


_NAME_RES = [
    (r"^(first|given)( legal)? name\b", "first_name"),
    (r"^(last|family)( legal)? name\b|^surname\b", "last_name"),
    (r"^((full|legal)( legal)? )?name$|^your name$|^full legal name\b", "full_name"),
    (r"^preferred (first )?name\b", "first_name"),
    (r"^e-?mail( address)?\b", "email"),
    (r"^(phone|mobile|telephone)\b", "phone"),
    (r"^linkedin\b", "linkedin"),
    (r"^github\b", "github"),
    (r"^(personal )?(website|portfolio)\b", "website"),
    (r"^(current )?location\b|^city$", "location"),
    (r"^country$|^(what|which) country\b", "country"),
    (r"how (did )?you (hear|heard|find|found|learn)", "how_heard"),
    (r"(legally )?(authorized|eligible) to work|work authorization|right to work", "work_authorization"),
    (r"sponsorship|require .*visa", "sponsorship"),
    (r"^(current|most recent|current/most recent)( \w+)? (company|employer)\b", "current_company"),
    (r"^(current|most recent|current/most recent)( \w+)? (job )?title\b", "current_title"),
]
_YESNO_STORED = r"(legally )?(authorized|eligible) to work|work authorization|right to work|sponsorship|require .*visa"
_DECLINE = re.compile(r"decline|prefer not|do not wish|don'?t wish|choose not|not to (say|disclose|answer)", re.I)
_EEO = re.compile(r"\b(gender|race|ethnicity|hispanic|latino|veteran|disability|sexual orientation|transgender)\b", re.I)


_CONSENTISH = re.compile(r"consent|agree|acknowledg|certify|attest|accommodat|authori[sz]e", re.I)
_PLACE_CLAIM = re.compile(r"\b(based|located|reside|live|lives|living)\b", re.I)
_QUESTION_LEAD = re.compile(r"\b(are you|do you|can you|will you|would you)\b")
_ONSITE = re.compile(
    r"in[- ]office|on-?site|in[- ]person|\b(work|working|commit|come|coming)\b.{0,40}\boffices?\b"
)
_RELOCATE = re.compile(r"\brelocat")
_SALARY = re.compile(r"(salary|compensation).{0,60}(expect|desired|range)|(expect|desired).{0,30}(salary|compensation)")
_NOTICE = re.compile(r"\bnotice period\b")
_START = re.compile(r"when (can|could) you start|earliest.{0,30}start|available to start|\bstart date\b")


def _yes_no_options_ok(entry: dict, value: str) -> bool:
    """A list or group must offer the stored word; Ashby's Yes/No buttons carry no option text."""
    options = [o.strip().casefold() for o in entry.get("options") or [] if o.strip()]
    return not options or any(o == value.casefold() or o.startswith(value.casefold() + " ") for o in options)


def _extra_answerable(entry: dict, label: str, answers: dict) -> bool:
    """The standard questions, from the label's own words and only when that answer is stored:
    never a consent, never a claim about where the student is, never a textarea or a file."""
    kind = entry["kind"]
    if kind in ("textarea", "file") or _CONSENTISH.search(label):
        return False
    yes_no_kind = kind in ("text", "radio", "select", "checkbox")
    if "willing_to_relocate" in answers and _RELOCATE.search(label) and _QUESTION_LEAD.search(label):
        return yes_no_kind and _yes_no_options_ok(entry, answers["willing_to_relocate"])
    if (
        "onsite_ok" in answers and _ONSITE.search(label) and _QUESTION_LEAD.search(label)
        and not _PLACE_CLAIM.search(label)
    ):
        return yes_no_kind and _yes_no_options_ok(entry, answers["onsite_ok"])
    if kind != "text" and not (kind in ("select", "radio") and entry.get("options")):
        return False
    if "salary_expectation" in answers and _SALARY.search(label):
        return kind == "text"
    if "notice_period" in answers and _NOTICE.search(label):
        return kind == "text" or any(answers["notice_period"].casefold() in o.casefold() for o in entry["options"])
    if "start_date" in answers and _START.search(label):
        return kind == "text"
    return False


def answerable(entry: dict, answers: dict | None = None) -> bool:
    answers = PROFILE if answers is None else answers
    label = _clean(entry["label"]).lower().rstrip(":?")
    kind = entry["kind"]
    if kind == "file":
        return bool(re.search(r"resume|cv|curriculum", label)) and "cover" not in label
    if kind == "checkbox":
        # Consent and acknowledgment boxes are never the student's answer; only a stored
        # yes/no (Ashby backs its Yes/No buttons with a checkbox) is.
        return bool(re.search(_YESNO_STORED, label)) or _extra_answerable(entry, label, answers)
    if _EEO.search(label):
        options = entry.get("options") or []
        return kind in ("select", "radio") and any(_DECLINE.search(o) for o in options)
    if kind in ("textarea",):
        return False
    for pattern, key in _NAME_RES:
        if re.search(pattern, label):
            return key in answers
    return _extra_answerable(entry, label, answers)


def expected_outcome(html: str, answers: dict | None = None) -> dict:
    fields = required_fields(html)
    unanswerable = [f["label"] or f["kind"] for f in fields if not answerable(f, answers)]
    return {
        "expected": "park" if unanswerable else "submit",
        "required": len(fields),
        "unanswerable": unanswerable,
    }
