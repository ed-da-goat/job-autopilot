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


def _label_text(node: Node, by_id: dict[str, Node]) -> str:
    """The question a control asks, from the page's own markup."""
    texts: list[str] = []
    if node.attrs.get("aria-label"):
        texts.append(node.attrs["aria-label"])
    for ident in node.attrs.get("aria-labelledby", "").split():
        if ident in by_id:
            texts.append(by_id[ident].text())
    own_id = node.attrs.get("id", "")
    if own_id:
        for other in by_id.values():
            if other.tag == "label" and other.attrs.get("for") == own_id:
                texts.append(other.text())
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
    if not texts or group:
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


def _is_required(node: Node, label_raw: str) -> bool:
    attrs = node.attrs
    return (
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
        for other in by_id.values():
            if other.tag == "label" and ident and other.attrs.get("for") == ident:
                raw += " " + other.text()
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
_DECLINE = re.compile(r"decline|prefer not|do not wish|don'?t wish|choose not|not to (say|disclose|answer)", re.I)
_EEO = re.compile(r"\b(gender|race|ethnicity|hispanic|latino|veteran|disability|sexual orientation|transgender)\b", re.I)


def answerable(entry: dict) -> bool:
    label = _clean(entry["label"]).lower().rstrip(":?")
    kind = entry["kind"]
    if kind == "file":
        return bool(re.search(r"resume|cv|curriculum", label)) and "cover" not in label
    if kind == "checkbox":
        return False  # consent and acknowledgment boxes are never the student's answer
    if _EEO.search(label):
        options = entry.get("options") or []
        return kind in ("select", "radio") and any(_DECLINE.search(o) for o in options)
    if kind in ("textarea",):
        return False
    for pattern, _key in _NAME_RES:
        if re.search(pattern, label):
            return True
    return False


def expected_outcome(html: str) -> dict:
    fields = required_fields(html)
    unanswerable = [f["label"] or f["kind"] for f in fields if not answerable(f)]
    return {
        "expected": "park" if unanswerable else "submit",
        "required": len(fields),
        "unanswerable": unanswerable,
    }
