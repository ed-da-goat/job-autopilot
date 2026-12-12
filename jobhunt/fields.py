"""Field presets: what to search for and how to read titles, per college major.

The tool was first tuned for one software/fintech search. Setting `field = "<id>"` at the
top level of `data/search-preferences.local.toml` swaps in a preset from this table: the job
titles that count, the skills a posting should mention, and the queries and categories the
job feeds ask for. Leave `field` unset and nothing here is used.

Title terms follow the lane's matching rules: whole-word, case-insensitive, and a trailing
"*" allows any word ending ("analyst*" matches "analysts"). The rubric reads the same terms.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FieldPreset:
    id: str
    label: str
    target_roles: tuple[str, ...]  # plain role names, shown to the student and used as the default role list
    include_title_terms: tuple[str, ...]  # a title with any of these is in the lane
    exclude_title_terms: tuple[str, ...]  # a title with any of these is dropped (added to the lane's own)
    skill_terms: tuple[str, ...]  # each one found in a posting adds to skill_match
    muse_categories: tuple[str, ...]  # The Muse job-feed categories
    search_queries: tuple[str, ...]  # role phrases for the Adzuna and Jooble feeds (level words are added)


def _p(id, label, roles, include, exclude, skills, muse, queries) -> FieldPreset:
    return FieldPreset(
        id=id, label=label, target_roles=tuple(roles), include_title_terms=tuple(include),
        exclude_title_terms=tuple(exclude), skill_terms=tuple(skills),
        muse_categories=tuple(muse), search_queries=tuple(queries),
    )


PRESETS: dict[str, FieldPreset] = {
    p.id: p
    for p in (
        _p(
            "software", "Software and computer science",
            ["software engineer", "backend engineer", "full stack engineer", "mobile engineer"],
            ["software", "swe", "developer*", "backend", "frontend", "full stack", "full-stack",
             "devops", "sre", "site reliability", "mobile engineer*", "ios engineer*", "android engineer*",
             "platform engineer*", "application engineer*", "web engineer*"],
            ["sales", "recruiter*", "technician*"],
            ["python", "java", "javascript", "typescript", "c++", "sql", "react", "git", "aws",
             "docker", "kubernetes", "rest api", "algorithms", "data structures", "linux"],
            ["Software Engineering", "Computer and IT"],
            ["software engineer", "backend developer", "full stack developer"],
        ),
        _p(
            "data", "Data science, analytics and machine learning",
            ["data analyst", "data scientist", "machine learning engineer", "business intelligence analyst"],
            ["data analyst*", "data scien*", "data engineer*", "analytics", "business intelligence", "bi analyst*",
             "machine learning", "ml engineer*", "ai engineer*", "research scientist*", "statistic*", "quantitative analyst*"],
            ["sales", "recruiter*"],
            ["python", "sql", "pandas", "tableau", "power bi", "excel", "statistics", "machine learning",
             "regression", "data visualization", "etl", "spark", "a/b testing"],
            ["Data and Analytics", "Data Science"],
            ["data analyst", "data scientist", "machine learning engineer"],
        ),
        _p(
            "electrical", "Electrical, computer engineering and hardware",
            ["electrical engineer", "hardware engineer", "embedded engineer", "firmware engineer"],
            ["electrical", "electronics", "hardware", "embedded", "firmware", "fpga", "asic", "rf engineer*",
             "power engineer*", "controls engineer*", "test engineer*", "validation engineer*", "systems engineer*",
             "design verification", "circuit*", "signal processing", "semiconductor*", "field applications engineer*"],
            ["sales representative", "recruiter*"],
            ["verilog", "vhdl", "matlab", "c++", "python", "pcb", "altium", "cadence", "spice", "oscilloscope",
             "embedded", "rtos", "fpga", "analog", "digital design", "labview"],
            ["Science and Engineering"],
            ["electrical engineer", "hardware engineer", "embedded software engineer"],
        ),
        _p(
            "mechanical", "Mechanical and aerospace engineering",
            ["mechanical engineer", "aerospace engineer", "design engineer", "manufacturing engineer"],
            ["mechanical", "aerospace", "aeronautical", "propulsion", "structures engineer*", "thermal engineer*",
             "design engineer*", "manufacturing engineer*", "product design", "test engineer*", "systems engineer*",
             "materials engineer*", "stress", "hvac", "cad", "r&d engineer*", "robotics engineer*", "flight"],
            ["sales representative", "recruiter*"],
            ["solidworks", "cad", "catia", "ansys", "fea", "cfd", "gd&t", "matlab", "thermodynamics",
             "manufacturing", "prototyping", "3d printing", "dfm", "mechanical design", "creo"],
            ["Science and Engineering", "Manufacturing and Warehouse"],
            ["mechanical engineer", "aerospace engineer", "manufacturing engineer"],
        ),
        _p(
            "industrial", "Industrial engineering, supply chain and operations",
            ["industrial engineer", "supply chain analyst", "operations analyst", "logistics analyst"],
            ["industrial engineer*", "supply chain", "logistics", "operations", "process engineer*", "manufacturing",
             "quality engineer*", "quality", "procurement", "purchasing", "sourcing", "planner*", "planning",
             "continuous improvement", "lean", "production", "inventory", "demand", "transportation", "warehouse",
             "distribution", "fulfillment", "supplier", "buyer*", "materials"],
            ["sales representative", "driver*", "recruiter*"],
            ["excel", "sql", "six sigma", "lean", "supply chain", "forecasting", "inventory", "sap", "erp",
             "simulation", "process improvement", "logistics", "procurement", "tableau", "power bi", "minitab"],
            ["Business Operations", "Manufacturing and Warehouse", "Data and Analytics"],
            ["industrial engineer", "supply chain analyst", "operations analyst", "logistics"],
        ),
        _p(
            "civil", "Civil, environmental and construction",
            ["civil engineer", "project engineer", "construction project coordinator", "environmental engineer"],
            ["civil", "construction", "structural", "geotechnical", "environmental", "transportation engineer*",
             "water", "site engineer*", "project engineer*", "field engineer*", "estimator*", "estimating",
             "project coordinator*", "surveyor*", "land development", "infrastructure", "sustainab*", "mep"],
            ["sales representative", "recruiter*", "superintendent"],
            ["autocad", "civil 3d", "revit", "bluebeam", "primavera", "procore", "excel", "gis", "hydrology",
             "structural analysis", "estimating", "scheduling", "osha", "project management", "stormwater"],
            ["Construction", "Science and Engineering"],
            ["civil engineer", "construction project engineer", "environmental engineer"],
        ),
        _p(
            "biomedical", "Biomedical, healthcare and life sciences",
            ["biomedical engineer", "clinical research associate", "quality engineer", "lab technician"],
            ["biomedical", "bioengineer*", "medical device*", "clinical", "research associate*", "laboratory",
             "lab", "biolog*", "pharma*", "regulatory", "quality engineer*", "r&d engineer*", "process engineer*",
             "healthcare", "health", "biotech*", "life science*", "genomic*", "bioinformatic*"],
            ["nurse*", "physician*", "sales representative", "recruiter*"],
            ["matlab", "python", "fda", "iso 13485", "gmp", "gxp", "pcr", "cell culture", "assay", "clinical trial",
             "cad", "solidworks", "statistics", "design controls", "validation"],
            ["Healthcare", "Science and Engineering"],
            ["biomedical engineer", "clinical research", "medical device engineer"],
        ),
        _p(
            "finance", "Finance, banking and investing",
            ["financial analyst", "investment banking analyst", "markets analyst", "risk analyst"],
            ["financial analyst*", "finance", "investment banking", "banking", "analyst*", "trading",
             "trader*", "markets", "sales and trading", "equity research", "credit", "risk", "treasury", "fp&a",
             "portfolio*", "asset management", "wealth", "private equity", "quantitative", "quant*", "valuation*"],
            ["teller*", "personal banker*", "loan officer*", "mortgage", "branch", "recruiter*"],
            ["excel", "financial modeling", "valuation", "dcf", "accounting", "sql", "python", "bloomberg",
             "powerpoint", "capital markets", "fp&a", "forecasting", "budgeting", "risk", "vba"],
            ["Accounting and Finance"],
            ["financial analyst", "investment banking analyst", "risk analyst"],
        ),
        _p(
            "consulting", "Consulting, strategy and business analysis",
            ["business analyst", "consultant", "strategy analyst", "management consulting analyst"],
            ["consult*", "business analyst*", "strategy", "strategic", "management analyst*",
             "analyst*", "advisory", "operations", "business operations", "bizops", "transformation",
             "implementation", "business development", "rotational", "leadership development"],
            ["recruiter*", "sales representative"],
            ["excel", "powerpoint", "sql", "tableau", "financial modeling", "market research", "problem solving",
             "process improvement", "stakeholder", "data analysis", "presentation", "project management"],
            ["Business Operations", "Management", "Corporate"],
            ["business analyst", "consultant", "strategy analyst"],
        ),
        _p(
            "accounting", "Accounting, audit and tax",
            ["staff accountant", "audit associate", "tax associate", "accounting analyst"],
            ["account*", "audit*", "tax", "assurance", "controller*", "cpa", "bookkeep*", "payroll",
             "accounts payable", "accounts receivable", "general ledger", "forensic", "financial reporting",
             "internal audit", "advisory"],
            ["recruiter*", "sales representative"],
            ["excel", "gaap", "sap", "quickbooks", "netsuite", "audit", "tax", "reconciliation", "general ledger",
             "financial reporting", "sox", "cpa", "oracle", "journal entries", "month-end"],
            ["Accounting and Finance"],
            ["staff accountant", "audit associate", "tax associate"],
        ),
        _p(
            "marketing", "Marketing, sales and communications",
            ["marketing associate", "sales development representative", "account executive", "brand marketing intern"],
            ["marketing", "brand", "sales", "business development", "account executive*", "account manager*",
             "account coordinator*", "communications", "social media", "content", "growth", "digital",
             "advertising", "media", "public relations", "customer success", "sdr", "bdr", "merchandis*"],
            ["recruiter*", "engineer*", "technician*"],
            ["excel", "google analytics", "seo", "social media", "hubspot", "salesforce", "copywriting", "canva",
             "adobe", "email marketing", "crm", "market research", "campaign", "powerpoint", "content"],
            ["Advertising and Marketing", "Sales", "Account Management"],
            ["marketing associate", "sales development representative", "account coordinator"],
        ),
        _p(
            "product", "Product management and design",
            ["associate product manager", "product analyst", "product operations", "program manager"],
            ["product manager*", "product management", "product analyst*", "product operations", "product owner*",
             "program manager*", "project manager*", "technical program", "apm", "product design*", "ux", "ui",
             "user experience", "user research*", "designer*"],
            ["recruiter*", "sales representative"],
            ["sql", "excel", "figma", "jira", "agile", "roadmap", "user research", "a/b testing", "analytics",
             "wireframe", "prototyping", "stakeholder", "go-to-market", "metrics", "scrum"],
            ["Product", "Design and UX", "Project Management"],
            ["associate product manager", "product analyst", "program manager"],
        ),
    )
}

# Plain "Season YYYY" internship words the scorer treats as early-career signals.
INTERN_TERMS = ("intern", "interns", "internship", "internships", "co-op", "coop")


MAX_FIELDS = 4  # most fields a student can pick at once


def get(field_id: str) -> FieldPreset:
    """The preset for `field_id`; ValueError naming the valid ids when it is unknown."""
    try:
        return PRESETS[field_id]
    except KeyError:
        raise ValueError(
            f"unknown field {field_id!r}; choose one of: {', '.join(PRESETS)}"
        ) from None


def list_presets() -> list[tuple[str, str]]:
    """(id, label) for every preset, in display order, for a setup screen."""
    return [(p.id, p.label) for p in PRESETS.values()]


def active_all() -> list[FieldPreset]:
    """Every preset chosen in the search preferences (one or several), [] when none is set."""
    from jobhunt import eligibility

    prefs = eligibility.load_preferences()
    ids = prefs.field_ids or ((prefs.field_id,) if prefs.field_id else ())
    return [get(fid) for fid in ids]


def active() -> FieldPreset | None:
    """The first preset chosen in the search preferences, or None when none is set."""
    chosen = active_all()
    return chosen[0] if chosen else None


def feed_queries(preset: FieldPreset, seeking: tuple[str, ...]) -> tuple[str, ...]:
    """Search phrases for the keyword-based feeds: role words plus the level the student wants."""
    out: list[str] = []
    for query in preset.search_queries:
        if "internship" in seeking:
            out.append(f"{query} intern")
        if "new_grad" in seeking or "internship" not in seeking:
            out.append(f"entry level {query}")
    return tuple(out)


def feed_search_queries(default: tuple[str, ...]) -> tuple[str, ...]:
    """The queries a keyword feed (Adzuna, Jooble, ZipRecruiter) should run: the chosen presets'
    role phrases at the student's level (every field's, in order), else the feed's own `default`."""
    from jobhunt import eligibility

    prefs = eligibility.load_preferences()
    chosen = active_all()
    if not chosen:
        return default
    return tuple(dict.fromkeys(q for p in chosen for q in feed_queries(p, prefs.seeking)))


def feed_muse_categories(default: tuple[str, ...]) -> tuple[str, ...]:
    """The Muse categories to fetch: every chosen preset's, else `default`."""
    chosen = active_all()
    if not chosen:
        return default
    return tuple(dict.fromkeys(c for p in chosen for c in p.muse_categories))


# Remotive's own category slugs (from its /remote-jobs/categories list), by preset. A preset
# missing here would skip the feed rather than pull unfiltered jobs.
REMOTIVE_CATEGORIES: dict[str, str] = {
    "software": "software-development",
    "data": "data",
    "electrical": "engineering",
    "mechanical": "engineering",
    "industrial": "supply-chain",
    "civil": "engineering",
    "biomedical": "medical",
    "finance": "finance",
    "accounting": "finance",
    "consulting": "strategy",
    "marketing": "marketing",
    "product": "product",
}


def feed_remotive_categories(default: str) -> list[str]:
    """The Remotive categories for the chosen presets (none: skip the feed), else `default`."""
    chosen = active_all()
    if not chosen:
        return [default]
    return list(dict.fromkeys(c for p in chosen if (c := REMOTIVE_CATEGORIES.get(p.id))))


def feed_remotive_category(default: str) -> str | None:
    """The Remotive category for the first chosen preset (None: skip the feed), else `default`."""
    cats = feed_remotive_categories(default)
    return cats[0] if cats else None
