import { useCallback, useEffect, useRef, useState } from "react";
import { Check } from "lucide-react";

export type WorkAuth = "citizen_or_pr" | "authorized_now_sponsor_later" | "needs_sponsorship";
export type Citizenship = "us_citizen" | "permanent_resident" | "other";
export interface Profile {
  full_name: string; preferred_name: string; email: string; phone: string; city: string; state: string;
  school: string; degree: string; major: string;
  grad_month: number | null; grad_year: number | null; gpa: string; linkedin: string;
  work_authorization: WorkAuth | ""; citizenship: Citizenship | ""; earliest_start: string;
  gender: string; race_ethnicity: string; hispanic_latino: string; veteran_status: string; disability_status: string;
}
type SelfIdKey = "gender" | "race_ethnicity" | "hispanic_latino" | "veteran_status" | "disability_status";
// What a stored choice means on the form: "No" is the long CC-305 wording, so a student who
// had a disability in the past does not pick it by mistake.
const CHOICE_TEXT: Record<string, string> = {
  "disability_status:No": "No, I do not have a disability and have not had one in the past",
  "disability_status:Yes": "Yes, I have a disability (or previously had a disability)",
};
const SELF_ID: Array<[SelfIdKey, string, string[]]> = [
  ["gender", "Gender", ["Male", "Female", "Non-binary"]],
  ["race_ethnicity", "Race or ethnicity", ["American Indian or Alaska Native", "Asian", "Black or African American",
    "Hispanic or Latino", "Native Hawaiian or Other Pacific Islander", "White", "Two or more races"]],
  ["hispanic_latino", "Are you Hispanic or Latino?", ["Yes", "No"]],
  ["veteran_status", "Veteran status", ["Not a protected veteran", "Protected veteran"]],
  ["disability_status", "Disability status", ["No", "Yes"]],
];
export type Term = "summer" | "fall" | "spring" | "winter";
const TERMS: Array<[Term, string]> = [["summer", "Summer"], ["fall", "Fall"], ["spring", "Spring"], ["winter", "Winter"]];
export const MAX_FIELDS = 4;
export interface Search {
  field: string;
  fields: string[];
  seeking: Array<"internship" | "new_grad">;
  locations: Array<{ city: string; state: string }>;
  remote_ok: boolean;
  terms: Term[];
}
export interface SetupState {
  steps: { profile: boolean; resume: boolean; search: boolean; jobs: boolean };
  complete: boolean;
  profile: Profile;
  resume: { present: boolean; filename: string; uploaded_at: string; mode: "base" | "tailor"; ai_found: boolean };
  search: Search;
  fields: Array<{ id: string; label: string }>;
  jobs: {
    state: "idle" | "running" | "done" | "failed"; message: string; found: number; matched: number;
    started_at: string; finished_at: string;
  };
  cover_letter?: CoverLetter;
}
export interface CoverLetter { template: string; attach: boolean; placeholders: string[]; max_chars: number }
interface CoverPreview { ok: boolean; text: string; lines: number; error: string }

type Errors = Record<string, string>;
type Outcome = { ok: true; state: SetupState } | { ok: false; errors: Errors; message: string };

async function call(path: string, init?: RequestInit): Promise<Outcome> {
  try {
    const response = await fetch(path, init);
    const body = await response.json().catch(() => ({}));
    if (response.ok) return { ok: true, state: body as SetupState };
    if (response.status === 422 && body.errors) return { ok: false, errors: body.errors, message: "" };
    return { ok: false, errors: {}, message: body.error || body.detail || "Something went wrong. Please try again." };
  } catch {
    return { ok: false, errors: {}, message: "Could not reach the app. Check that it is still running, then try again." };
  }
}

const jsonPost = (path: string, body: unknown) =>
  call(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

const AUTH_OPTIONS: Array<[WorkAuth, string]> = [
  ["citizen_or_pr", "U.S. citizen or permanent resident"],
  ["authorized_now_sponsor_later", "Allowed to work now, will need sponsorship later (F-1 OPT/CPT)"],
  ["needs_sponsorship", "Need sponsorship to work"],
];

const CITIZENSHIP_OPTIONS: Array<[Citizenship, string]> = [
  ["us_citizen", "U.S. citizen"],
  ["permanent_resident", "Permanent resident (green card)"],
  ["other", "Something else"],
];

function StepCard({ n, title, done, intro, children }: { n: number; title: string; done: boolean; intro?: string; children: React.ReactNode }) {
  const id = `step-${n}`;
  return <section className="panel setup-step" aria-labelledby={id}>
    <div className="setup-step-head">
      <span className={done ? "step-mark done" : "step-mark"} aria-hidden="true">{done ? <Check size={15}/> : n}</span>
      <h2 id={id}>{title}</h2>
      {done && <span className="step-done"><Check size={13} aria-hidden="true"/> Done</span>}
    </div>
    {intro && <p className="step-intro">{intro}</p>}
    {children}
  </section>;
}

function Field({ id, label, hint, optional, error, children }: {
  id: string; label: string; hint?: string; optional?: boolean; error?: string; children: React.ReactNode;
}) {
  return <div className="setup-field">
    <label htmlFor={id}>{label}{optional && <span className="optional"> (optional)</span>}</label>
    {children}
    {hint && <small id={`${id}-hint`}>{hint}</small>}
    {error && <small className="field-error" id={`${id}-error`}>{error}</small>}
  </div>;
}

const describedBy = (id: string, hint?: string, error?: string) =>
  [hint ? `${id}-hint` : "", error ? `${id}-error` : ""].filter(Boolean).join(" ") || undefined;

function SaveRow({ busy, label, error, saved }: { busy: boolean; label: string; error: string; saved: boolean }) {
  return <div className="setup-actions">
    <button type="submit" className="primary" disabled={busy}>{busy ? "Saving…" : label}</button>
    {saved && !busy && !error && <span className="saved-note" role="status">Saved</span>}
    {error && <span className="error-text" role="alert">{error}</span>}
  </div>;
}

function ProfileStep({ state, onState }: { state: SetupState; onState: (s: SetupState) => void }) {
  const [form, setForm] = useState<Profile>(state.profile);
  const [errors, setErrors] = useState<Errors>({});
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const set = <K extends keyof Profile>(key: K, value: Profile[K]) => setForm((f) => ({ ...f, [key]: value }));
  const year = new Date().getFullYear();
  const years = Array.from({ length: 9 }, (_, i) => year - 1 + i);

  const text = (key: keyof Profile, label: string, opts: { hint?: string; optional?: boolean; type?: string; auto?: string } = {}) => {
    const id = `profile-${key}`;
    return <Field id={id} label={label} hint={opts.hint} optional={opts.optional} error={errors[key]}>
      <input id={id} type={opts.type || "text"} autoComplete={opts.auto} value={(form[key] as string) ?? ""}
        aria-invalid={errors[key] ? true : undefined} aria-describedby={describedBy(id, opts.hint, errors[key])}
        onChange={(e) => set(key, e.target.value as never)}/>
    </Field>;
  };

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErrors({}); setMessage(""); setSaved(false);
    const result = await jsonPost("/api/setup/profile", form);
    setBusy(false);
    if (result.ok) { setSaved(true); onState(result.state); } else { setErrors(result.errors); setMessage(result.message); }
  }

  return <StepCard n={1} title="About you" done={state.steps.profile} intro="This fills in application forms for you. It stays on this computer.">
    <form onSubmit={submit} noValidate>
      <div className="setup-grid">
        {text("full_name", "Full name", { auto: "name", hint: "As on your ID" })}
        {text("preferred_name", "Preferred first name", { optional: true, hint: "Only if you go by another name. Fills 'Preferred name' and 'Nickname' boxes; legal name boxes keep your full name above." })}
        {text("email", "Email", { type: "email", auto: "email" })}
        {text("phone", "Phone", { type: "tel", auto: "tel" })}
        {text("city", "City", { auto: "address-level2" })}
        {text("state", "State", { hint: "Two letters, like GA", auto: "address-level1" })}
        {text("school", "School")}
        {text("degree", "Degree", { hint: "For example, B.S." })}
        {text("major", "Major")}
        <Field id="profile-grad_month" label="Graduation month" error={errors.grad_month}>
          <select id="profile-grad_month" value={form.grad_month ?? ""} aria-invalid={errors.grad_month ? true : undefined}
            aria-describedby={describedBy("profile-grad_month", undefined, errors.grad_month)}
            onChange={(e) => set("grad_month", e.target.value ? Number(e.target.value) : null)}>
            <option value="">Choose a month</option>
            {MONTHS.map((m, i) => <option key={m} value={i + 1}>{m}</option>)}
          </select>
        </Field>
        <Field id="profile-grad_year" label="Graduation year" error={errors.grad_year}>
          <select id="profile-grad_year" value={form.grad_year ?? ""} aria-invalid={errors.grad_year ? true : undefined}
            aria-describedby={describedBy("profile-grad_year", undefined, errors.grad_year)}
            onChange={(e) => set("grad_year", e.target.value ? Number(e.target.value) : null)}>
            <option value="">Choose a year</option>
            {years.map((y) => <option key={y} value={y}>{y}</option>)}
          </select>
        </Field>
        {text("gpa", "GPA", { optional: true })}
        {text("linkedin", "LinkedIn address", { optional: true, hint: "Paste the link to your profile" })}
        {text("earliest_start", "Earliest start date", { hint: "e.g. May 2027" })}
      </div>
      <fieldset className="setup-radios" aria-describedby={errors.work_authorization ? "profile-auth-error" : undefined}>
        <legend>Work authorization</legend>
        {AUTH_OPTIONS.map(([value, label]) => <label key={value} className="choice">
          <input type="radio" name="work_authorization" value={value} checked={form.work_authorization === value}
            onChange={() => setForm((f) => ({ ...f, work_authorization: value, citizenship: value === "citizen_or_pr" ? f.citizenship : "" }))}/>
          <span>{label}</span>
        </label>)}
        {errors.work_authorization && <small className="field-error" id="profile-auth-error">{errors.work_authorization}</small>}
      </fieldset>
      {form.work_authorization === "citizen_or_pr" && <fieldset className="setup-radios" aria-describedby={errors.citizenship ? "profile-citizenship-error" : undefined}>
        <legend>Citizenship (optional)</legend>
        <small>Defense and space employers ask this. Your answer is only used with “Fill them and let me press Send”, so you can check it first. With “Send applications for me”, those questions are left for you.</small>
        {CITIZENSHIP_OPTIONS.map(([value, label]) => <label key={value} className="choice">
          <input type="radio" name="citizenship" value={value} checked={form.citizenship === value}
            onChange={() => set("citizenship", value)}/>
          <span>{label}</span>
        </label>)}
        {errors.citizenship && <small className="field-error" id="profile-citizenship-error">{errors.citizenship}</small>}
      </fieldset>}
      <fieldset className="setup-radios">
        <legend>Voluntary self-identification (optional)</legend>
        <small>Optional. Forms will say 'decline to answer' unless you choose otherwise.</small>
        {SELF_ID.map(([key, label, choices]) => <Field key={key} id={`profile-${key}`} label={label} error={errors[key]}>
          <select id={`profile-${key}`} value={form[key] || "Decline"}
            aria-invalid={errors[key] ? true : undefined} aria-describedby={describedBy(`profile-${key}`, undefined, errors[key])}
            onChange={(e) => set(key, e.target.value)}>
            <option value="Decline">Decline</option>
            {choices.map((c) => <option key={c} value={c}>{CHOICE_TEXT[`${key}:${c}`] ?? c}</option>)}
          </select>
        </Field>)}
      </fieldset>
      <SaveRow busy={busy} label="Save about you" error={message} saved={saved}/>
    </form>
  </StepCard>;
}

function formatDate(value: string) {
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" });
}

function ResumeStep({ state, onState }: { state: SetupState; onState: (s: SetupState) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const { resume } = state;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!file) { setError("Choose a PDF or Word file first."); return; }
    setBusy(true); setError(""); setSaved(false);
    const data = new FormData();
    data.append("file", file);
    const result = await call("/api/setup/resume", { method: "POST", body: data });
    setBusy(false);
    if (result.ok) { setSaved(true); setFile(null); if (input.current) input.current.value = ""; onState(result.state); }
    else setError(result.message || Object.values(result.errors)[0] || "That file could not be saved.");
  }

  return <StepCard n={2} title="Your resume" done={state.steps.resume} intro="Upload your resume as a PDF or Word (.docx) file, up to 5 MB.">
    {resume.present && <p className="saved-file">Saved: <strong>{resume.filename}</strong>{resume.uploaded_at && <> on {formatDate(resume.uploaded_at)}</>}</p>}
    <form onSubmit={submit} noValidate>
      <Field id="resume-file" label={resume.present ? "Replace your resume" : "Resume file"} error={error || undefined}>
        <input id="resume-file" ref={input} type="file" accept=".pdf,.docx,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          aria-describedby={error ? "resume-file-error" : undefined}
          onChange={(e) => { setFile(e.target.files?.[0] ?? null); setError(""); }}/>
      </Field>
      <p className="step-note">{resume.present && resume.mode === "tailor"
        ? "Resume tailoring is on: with “Fill them and let me press Send”, AI may reword your resume for each job. With “Send applications for me”, your own file is always uploaded."
        : "Resume tailoring is off, so the tool uses your own resume without changing it. That includes “Send applications for me”."}</p>
      <div className="setup-actions">
        <button type="submit" className="primary" disabled={busy}>{busy ? "Uploading…" : "Upload resume"}</button>
        {saved && !busy && <span className="saved-note" role="status">Saved</span>}
      </div>
    </form>
  </StepCard>;
}

function SearchStep({ state, onState }: { state: SetupState; onState: (s: SetupState) => void }) {
  const [form, setForm] = useState<Search>({ ...state.search, fields: state.search.fields ?? (state.search.field ? [state.search.field] : []) });
  const [city, setCity] = useState("");
  const [region, setRegion] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);

  const toggleField = (id: string) => setForm((f) => {
    const next = f.fields.includes(id) ? f.fields.filter((x) => x !== id) : [...f.fields, id].slice(0, MAX_FIELDS);
    return { ...f, fields: next, field: next[0] ?? "" };
  });
  const toggle = (kind: "internship" | "new_grad") => setForm((f) => ({
    ...f, seeking: f.seeking.includes(kind) ? f.seeking.filter((k) => k !== kind) : [...f.seeking, kind],
  }));
  // Nothing ticked means every term; the list sent is empty then.
  const toggleTerm = (term: Term) => setForm((f) => ({
    ...f, terms: f.terms.includes(term) ? f.terms.filter((t) => t !== term) : [...f.terms, term],
  }));
  const addLocation = () => {
    if (!city.trim() || !region.trim()) return;
    setForm((f) => ({ ...f, locations: [...f.locations, { city: city.trim(), state: region.trim().toUpperCase() }] }));
    setCity(""); setRegion("");
  };
  const err = (key: string) => errors[key];

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErrors({}); setMessage(""); setSaved(false);
    const result = await jsonPost("/api/setup/search", form);
    setBusy(false);
    if (result.ok) { setSaved(true); onState(result.state); } else { setErrors(result.errors); setMessage(result.message); }
  }

  return <StepCard n={3} title="What you're looking for" done={state.steps.search}>
    <form onSubmit={submit} noValidate>
      <fieldset className="setup-radios" aria-describedby={err("field") ? "search-field-error" : undefined}>
        <legend>Fields</legend>
        {state.fields.map((f) => {
          const on = form.fields.includes(f.id);
          return <label className="choice" key={f.id}>
            <input type="checkbox" checked={on} disabled={!on && form.fields.length >= MAX_FIELDS}
              onChange={() => toggleField(f.id)}/><span>{f.label}</span>
          </label>;
        })}
        <small>Pick up to {MAX_FIELDS}. A job that fits any of them is kept.</small>
        {err("field") && <small className="field-error" id="search-field-error">{err("field")}</small>}
      </fieldset>
      <fieldset className="setup-radios" aria-describedby={err("seeking") ? "search-seeking-error" : undefined}>
        <legend>Kind of job</legend>
        <label className="choice"><input type="checkbox" checked={form.seeking.includes("internship")} onChange={() => toggle("internship")}/><span>Internship</span></label>
        <label className="choice"><input type="checkbox" checked={form.seeking.includes("new_grad")} onChange={() => toggle("new_grad")}/><span>New-grad full-time</span></label>
        <small>Pick at least one.</small>
        {err("seeking") && <small className="field-error" id="search-seeking-error">{err("seeking")}</small>}
      </fieldset>
      <fieldset className="setup-radios" aria-describedby={err("terms") ? "search-terms-error" : undefined}>
        <legend>Internship or co-op term</legend>
        {TERMS.map(([id, label]) => <label className="choice" key={id}>
          <input type="checkbox" checked={form.terms.includes(id)} onChange={() => toggleTerm(id)}/><span>{label}</span>
        </label>)}
        <small>Leave all unticked to see every term. Posts that do not name a term always stay.</small>
        {err("terms") && <small className="field-error" id="search-terms-error">{err("terms")}</small>}
      </fieldset>
      <fieldset className="setup-radios" aria-describedby={err("locations") ? "search-locations-error" : undefined}>
        <legend>Where you would work</legend>
        {form.locations.length > 0 && <ul className="location-list">
          {form.locations.map((loc, i) => <li key={`${loc.city}-${loc.state}-${i}`}>
            <span>{loc.city}, {loc.state}</span>
            <button type="button" aria-label={`Remove ${loc.city}, ${loc.state}`}
              onClick={() => setForm((f) => ({ ...f, locations: f.locations.filter((_, j) => j !== i) }))}>Remove</button>
          </li>)}
        </ul>}
        <div className="location-add">
          <div className="setup-field"><label htmlFor="loc-city">City</label>
            <input id="loc-city" value={city} onChange={(e) => setCity(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addLocation(); } }}/></div>
          <div className="setup-field"><label htmlFor="loc-state">State</label>
            <input id="loc-state" value={region} maxLength={2} onChange={(e) => setRegion(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); addLocation(); } }}/></div>
          <button type="button" onClick={addLocation}>Add place</button>
        </div>
        {err("locations") && <small className="field-error" id="search-locations-error">{err("locations")}</small>}
      </fieldset>
      <label className="choice"><input type="checkbox" checked={form.remote_ok} onChange={(e) => setForm((f) => ({ ...f, remote_ok: e.target.checked }))}/><span>Open to remote</span></label>
      <SaveRow busy={busy} label="Save what you're looking for" error={message} saved={saved}/>
    </form>
  </StepCard>;
}

function JobsStep({ state, onState, onOpenAutopilot }: { state: SetupState; onState: (s: SetupState) => void; onOpenAutopilot?: () => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ready = state.steps.profile && state.steps.resume && state.steps.search;
  const running = state.jobs.state === "running";

  useEffect(() => {
    if (!running) return;
    const timer = setInterval(async () => {
      const result = await call("/api/setup");
      if (result.ok) onState(result.state);
    }, 3000);
    return () => clearInterval(timer);
  }, [running, onState]);

  async function start() {
    setBusy(true); setError("");
    const result = await call("/api/setup/find-jobs", { method: "POST" });
    setBusy(false);
    if (result.ok) onState(result.state); else setError(result.message || "Could not start the search.");
  }

  const { jobs } = state;
  return <StepCard n={4} title="Find jobs" done={state.steps.jobs} intro="This looks through company job boards for roles that fit you. It can take a few minutes.">
    {!ready && <p className="step-note">Finish the first three steps to turn this on.</p>}
    <div className="setup-actions">
      <button type="button" className="primary" onClick={start} disabled={!ready || running || busy}>
        {running ? "Looking for jobs…" : jobs.state === "done" ? "Look again" : "Find jobs"}
      </button>
      {error && <span className="error-text" role="alert">{error}</span>}
    </div>
    {jobs.state !== "idle" && <div className="jobs-status" role="status" aria-live="polite">
      {jobs.message && <p>{jobs.message}</p>}
      {!jobs.message.includes(String(jobs.found)) && <p className="jobs-counts">Found {jobs.found} · Matched to you {jobs.matched}</p>}
      {jobs.state === "failed" && <p className="error-text">The search stopped before it finished. You can try again.</p>}
    </div>}
    {jobs.state === "done" && jobs.matched > 0 && onOpenAutopilot && <div className="setup-actions">
      <button type="button" className="primary" onClick={onOpenAutopilot}>Next: do practice runs</button>
    </div>}
  </StepCard>;
}

function CoverLetterStep({ state, onState }: { state: SetupState; onState: (s: SetupState) => void }) {
  const stored = state.cover_letter;
  const [template, setTemplate] = useState(stored?.template ?? "");
  const [attach, setAttach] = useState(stored?.attach ?? false);
  const [errors, setErrors] = useState<Errors>({});
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [shown, setShown] = useState<CoverPreview | null>(null);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErrors({}); setMessage(""); setSaved(false);
    const result = await jsonPost("/api/setup/cover-letter", { template, attach });
    setBusy(false);
    if (result.ok) { setSaved(true); onState(result.state); } else { setErrors(result.errors); setMessage(result.message); }
  }

  async function show() {
    setShown(null); setMessage("");
    try {
      const response = await fetch("/api/setup/cover-letter/preview", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ template }),
      });
      const body = await response.json().catch(() => ({}));
      if (response.ok) setShown(body as CoverPreview);
      else setErrors(body.errors ?? {});
    } catch { setMessage("Could not reach the app. Check that it is still running, then try again."); }
  }

  return <section className="panel setup-step" aria-labelledby="step-cover">
    <div className="setup-step-head"><h2 id="step-cover">Cover letter (optional)</h2></div>
    <p className="step-intro">
      Write your own letter. When a form asks for one, this is attached as a PDF. Nothing is written for you.
      Use {"{{company}}"} and {"{{role}}"} where the company name and job title should go. No other double braces are allowed.
      A letter that does not fit one page is never cut: that form waits for you instead.
    </p>
    <form onSubmit={submit} noValidate>
      <Field id="cover-template" label="Your cover letter" error={errors.template}>
        <textarea id="cover-template" rows={12} value={template} aria-invalid={errors.template ? true : undefined}
          aria-describedby={describedBy("cover-template", undefined, errors.template)}
          onChange={(e) => { setTemplate(e.target.value); setShown(null); }}/>
      </Field>
      <div className="setup-field">
        <label htmlFor="cover-attach">
          <input id="cover-attach" type="checkbox" checked={attach} onChange={(e) => setAttach(e.target.checked)}/>
          {" "}Attach my cover letter when a form asks for one
        </label>
        {errors.attach && <small className="field-error">{errors.attach}</small>}
      </div>
      <div className="setup-actions">
        <button type="button" onClick={show} disabled={busy || !template.trim()}>Preview</button>
      </div>
      {shown && (shown.ok
        ? <pre aria-label="Cover letter preview" className="cover-preview">{shown.text}</pre>
        : <div className="error-text" role="alert">{shown.error}</div>)}
      <SaveRow busy={busy} label="Save cover letter" error={message} saved={saved}/>
    </form>
  </section>;
}

export function Setup({ onState, onOpenAutopilot }: { onState?: (s: SetupState) => void; onOpenAutopilot?: () => void }) {
  const [state, setState] = useState<SetupState | null>(null);
  const [loadError, setLoadError] = useState("");
  const update = useCallback((s: SetupState) => { setState(s); onState?.(s); }, [onState]);

  useEffect(() => {
    let live = true;
    call("/api/setup").then((r) => {
      if (!live) return;
      if (r.ok) update(r.state); else setLoadError(r.message || "Could not load setup.");
    });
    return () => { live = false; };
  }, [update]);

  return <>
    <header className="page-header"><div><h1>Set up</h1><span>Four short steps. It takes a few minutes, and you can come back any time.</span></div></header>
    {loadError && <div className="health-warning" role="alert">{loadError}</div>}
    {!state && !loadError && <div className="loading">Loading…</div>}
    {state && <div className="setup-steps">
      <ProfileStep state={state} onState={update}/>
      <ResumeStep state={state} onState={update}/>
      <SearchStep state={state} onState={update}/>
      <JobsStep state={state} onState={update} onOpenAutopilot={onOpenAutopilot}/>
      <CoverLetterStep state={state} onState={update}/>
    </div>}
  </>;
}
