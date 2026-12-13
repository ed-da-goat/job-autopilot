import { useCallback, useEffect, useState } from "react";
import { otherCompanies, type BankAnswer } from "./answerBank";

export interface RecentOutcome {
  posting_id: string | number; company: string; title: string;
  outcome: "dry_run" | "submitted" | "handed_off" | "parked" | "blocked";
  reason: string; screenshot: string; at: string;
  items?: string[];
}
export interface NeedsYouItem {
  posting_id: string | number; company: string; title: string; url: string; items: string[];
}
export interface Question {
  id: string; label: string; key: string; kind: "text" | "choice" | "yesno"; options?: string[];
  blocks: number; companies: string[];
}
export interface JobQuestion {
  posting_id: number; company: string; title: string; id: string; label: string;
  kind: "text" | "choice" | "yesno" | "essay"; options: string[];
  max?: number; // an essay box's own character limit
  multi?: boolean; // a menu that takes several options: shown as checkboxes, saved as a list
  section?: string; // the group heading above the question on the form ("Emergency contact")
  menu?: boolean; // a menu the scan read from the form: one option, shown as radio buttons
}
export interface AutopilotState {
  armed: boolean; armed_at: string; submit: "handoff" | "click";
  dry_runs: { done: number; needed: number };
  caps: { daily: number; per_company_30d: number; max_daily: number };
  today: { submitted: number; parked: number };
  run: { state: "idle" | "running" | "done" | "failed"; kind: "practice" | "real" | ""; message: string; started_at: string; finished_at: string };
  schedule: { enabled: boolean; time: string; installed: boolean; how: "launchd" | "task-scheduler" | "cron" | "" };
  recent: RecentOutcome[];
  needs_you: NeedsYouItem[];
  questions?: Question[];
  job_questions?: JobQuestion[];
}

type Errors = Record<string, string>;
type Outcome = { ok: true; state: AutopilotState } | { ok: false; errors: Errors; message: string };

async function call(path: string, init?: RequestInit): Promise<Outcome> {
  try {
    const response = await fetch(path, init);
    const body = await response.json().catch(() => ({}));
    if (response.ok) return { ok: true, state: body as AutopilotState };
    if (body.errors && typeof body.errors === "object") return { ok: false, errors: body.errors, message: "" };
    return { ok: false, errors: {}, message: body.error || body.detail || "Something went wrong. Please try again." };
  } catch {
    return { ok: false, errors: {}, message: "Could not reach the app. Check that it is still running, then try again." };
  }
}

// The answer bank is served apart from the page state: {answer_bank: [...]}.
type BankOutcome = { ok: true; bank: BankAnswer[] } | { ok: false; message: string };
async function bankCall(path: string, init?: RequestInit): Promise<BankOutcome> {
  try {
    const response = await fetch(path, init);
    const body = await response.json().catch(() => ({}));
    if (response.ok) return { ok: true, bank: Array.isArray(body.answer_bank) ? body.answer_bank : [] };
    return { ok: false, message: body.error || body.detail || "Something went wrong. Please try again." };
  } catch {
    return { ok: false, message: "Could not reach the app. Check that it is still running, then try again." };
  }
}
interface BankProps { bank: BankAnswer[]; onBank: (b: BankAnswer[]) => void; }

const jsonPost = (path: string, body?: unknown) =>
  call(path, body === undefined ? { method: "POST" } : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

const OUTCOMES: Record<RecentOutcome["outcome"], string> = {
  dry_run: "Practice: filled, not sent",
  submitted: "Sent",
  handed_off: "Filled, waiting for you to press Send",
  parked: "Needs you",
  blocked: "Stopped",
};

const MAX_ITEMS = 5;

const HOW: Record<string, string> = {
  launchd: "Scheduled with macOS",
  "task-scheduler": "Scheduled with Windows Task Scheduler",
  cron: "Scheduled with cron",
};

const screenshotUrl = (path: string) => `/api/autopilot/screenshot?path=${encodeURIComponent(path)}`;

function Section({ id, title, intro, children }: { id: string; title: string; intro?: string; children: React.ReactNode }) {
  return <section className="panel setup-step" aria-labelledby={id}>
    <div className="setup-step-head"><h2 id={id}>{title}</h2></div>
    {intro && <p className="step-intro">{intro}</p>}
    {children}
  </section>;
}

function Message({ text }: { text: string }) {
  return text ? <span className="error-text" role="alert">{text}</span> : null;
}

function PracticeSection({ state, onState }: { state: AutopilotState; onState: (s: AutopilotState) => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const running = state.run.state === "running";
  const { done, needed } = state.dry_runs;
  async function start() {
    setBusy(true); setError("");
    const r = await jsonPost("/api/autopilot/practice");
    setBusy(false);
    if (r.ok) onState(r.state); else setError(r.message || Object.values(r.errors).join(" "));
  }
  return <Section id="ap-practice" title="Practice runs"
    intro="The tool fills in real applications but does not send them. That lets you check its work before you trust it.">
    <p className="step-note" id="ap-practice-count">{Math.min(done, needed)} of {needed} practice runs done</p>
    <div className="setup-actions">
      {!state.armed && <button type="button" className="primary" onClick={start} disabled={running || busy} aria-describedby="ap-practice-count">
        {running ? "Practicing…" : "Run practice applications"}
      </button>}
      <Message text={error}/>
    </div>
    {(running || state.run.state === "failed" || state.run.state === "done") && state.run.kind === "practice" &&
      <div className="jobs-status" role="status" aria-live="polite">
        {running && <p>Practice is running. This can take a few minutes. Chrome may open by itself.</p>}
        {state.run.state === "done" && <p>{state.run.message || "Practice finished."}</p>}
        {state.run.state === "failed" && <p className="error-text">Practice stopped before it finished. You can try again.</p>}
      </div>}
  </Section>;
}

function CheckSection({ state }: { state: AutopilotState }) {
  return <Section id="ap-check" title="Check its work"
    intro="Open the filled form for each practice run and read every answer. Do this before you turn on auto-send.">
    {state.recent.length === 0 ? <p className="step-note">Nothing yet. Run the practice applications first.</p> :
      <ul className="ap-list">
        {state.recent.map((r) => <li key={`${r.posting_id}-${r.at}-${r.outcome}`}>
          <div>
            <strong>{r.company}</strong> <span>{r.title}</span>
            <small>{OUTCOMES[r.outcome] ?? r.outcome}{!r.items?.length && r.reason ? `. ${r.reason}` : ""}</small>
            {r.items && r.items.length > 0 && <ul className="ap-todo">
              {r.items.slice(0, MAX_ITEMS).map((line) => <li key={line}>{line}</li>)}
              {r.items.length > MAX_ITEMS && <li>and {r.items.length - MAX_ITEMS} more</li>}
            </ul>}
          </div>
          {r.outcome === "dry_run" && r.screenshot &&
            <a href={screenshotUrl(r.screenshot)} target="_blank" rel="noreferrer"
               aria-label={`See the filled form for ${r.company}, ${r.title}`}>See the filled form</a>}
        </li>)}
      </ul>}
  </Section>;
}

function QuestionRow({ q, onState }: { q: Question; onState: (s: AutopilotState) => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const options = q.kind === "yesno" ? ["Yes", "No"] : q.kind === "choice" ? q.options ?? [] : [];
  const inputId = `ap-q-${q.id.replace(/[^a-z0-9]+/gi, "-")}`;
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    const r = await jsonPost("/api/autopilot/answer", { id: q.id, value });
    setBusy(false);
    if (r.ok) onState(r.state); else setError(r.message || Object.values(r.errors).join(" "));
  }
  const hold = q.blocks > 0
    ? `Holding up ${q.blocks} ${q.blocks === 1 ? "application" : "applications"}${q.companies.length ? `: ${q.companies.slice(0, 3).join(", ")}${q.companies.length > 3 ? " and more" : ""}` : ""}`
    : "Many forms ask this";
  return <li>
    <form onSubmit={save} noValidate className="ap-question">
      <div>
        <label htmlFor={inputId}><strong>{q.label}</strong></label>
        <small>{hold}</small>
      </div>
      <div className="setup-actions">
        {options.length > 0
          ? <select id={inputId} value={value} onChange={(e) => setValue(e.target.value)}>
              <option value="">Choose</option>
              {options.map((o) => <option key={o} value={o}>{o}</option>)}
            </select>
          : <input id={inputId} type="text" value={value} maxLength={300} onChange={(e) => setValue(e.target.value)}/>}
        <button type="submit" className="primary" disabled={busy || !value.trim()}>{busy ? "Saving…" : "Save"}</button>
        <Message text={error}/>
      </div>
    </form>
  </li>;
}

function QuestionsSection({ state, onState }: { state: AutopilotState; onState: (s: AutopilotState) => void }) {
  const questions = state.questions ?? [];
  return <Section id="ap-questions" title="Questions holding up applications"
    intro="Answer a question once and every later application that asks it is filled in for you. Answers that are consent, legal or in your own words stay on the form.">
    {questions.length === 0 ? <p className="step-note">No questions are holding anything up.</p> :
      <ul className="ap-list">{questions.map((q) => <QuestionRow key={q.id} q={q} onState={onState}/>)}</ul>}
  </Section>;
}

function JobQuestionRow({ q, bank, onBank, onState }: { q: JobQuestion; onState: (s: AutopilotState) => void } & BankProps) {
  if (q.kind === "essay") return <EssayJobQuestionRow q={q} bank={bank} onBank={onBank} onState={onState}/>;
  if (q.options.length > 0 && q.multi) return <MultiJobQuestionRow q={q} onState={onState}/>;
  if (q.options.length > 0 && q.menu) return <RadioJobQuestionRow q={q} onState={onState}/>;
  return <SingleJobQuestionRow q={q} onState={onState}/>;
}

// An essay or long-text question: a box for the student's own words, and a list of his saved answers
// that only fills the box. Nothing is saved for the job until he presses the button, and a text that
// names another company asks him to confirm first.
function EssayJobQuestionRow({ q, bank, onBank, onState }: { q: JobQuestion; onState: (s: AutopilotState) => void } & BankProps) {
  const [value, setValue] = useState("");
  const [picked, setPicked] = useState<BankAnswer | null>(null);
  const [title, setTitle] = useState("");
  const [confirm, setConfirm] = useState(false);
  const [serverWarning, setServerWarning] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const inputId = `ap-jq-${q.posting_id}-${q.id.replace(/[^a-z0-9]+/gi, "-")}`;
  const named = picked && value === picked.text ? otherCompanies(picked.companies, q.company) : [];
  const warning = serverWarning || (named.length > 0
    ? `This saved answer names ${named.join(", ")}. This job is ${q.company}.` : "");
  const tooLong = !!q.max && value.length > q.max;
  function choose(id: string) {
    const found = bank.find((b) => String(b.id) === id) ?? null;
    setPicked(found); setConfirm(false); setServerWarning("");
    if (found) setValue(found.text);
  }
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    const r = await jsonPost("/api/autopilot/answer-for-job",
      { posting_id: q.posting_id, id: q.id, value, ...(confirm ? { confirm_companies: true } : {}) });
    setBusy(false);
    if (r.ok) { onState(r.state); return; }
    const message = r.message || Object.values(r.errors).join(" ");
    if (message.startsWith("This answer names another company")) setServerWarning(message); else setError(message);
  }
  async function keep(e: React.MouseEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    const r = await bankCall("/api/autopilot/bank",
      { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ title, text: value }) });
    setBusy(false);
    if (r.ok) { onBank(r.bank); setTitle(""); } else setError(r.message);
  }
  return <form onSubmit={save} noValidate className="ap-question ap-essay">
    <div>
      {q.section && <small className="ap-section">{q.section}</small>}
      <label htmlFor={inputId}>{q.label}</label>
      <small>Your own words, for this job only. Nothing is written for you.</small>
    </div>
    {bank.length > 0 && <label className="ap-choice">Use a saved answer{" "}
      <select value={picked ? String(picked.id) : ""} onChange={(e) => choose(e.target.value)}>
        <option value="">Choose</option>
        {bank.map((b) => <option key={b.id} value={String(b.id)}>{b.title}</option>)}
      </select>
    </label>}
    <textarea id={inputId} rows={6} value={value} onChange={(e) => { setValue(e.target.value); setConfirm(false); setServerWarning(""); }}/>
    {q.max ? <small>{value.length} of {q.max} characters</small> : null}
    {warning && <p role="alert" className="ap-warning">{warning}
      <label className="ap-choice"><input type="checkbox" checked={confirm} onChange={(e) => setConfirm(e.target.checked)}/>
        {" "}Save it for this job anyway</label></p>}
    <div className="setup-actions">
      <button type="submit" disabled={busy || !value.trim() || tooLong || (!!warning && !confirm)}>
        {busy ? "Saving…" : "Answer for this job"}</button>
      <input type="text" aria-label="Title for a saved answer" placeholder="Title to keep it" maxLength={80}
        value={title} onChange={(e) => setTitle(e.target.value)}/>
      <button type="button" disabled={busy || !value.trim() || !title.trim()} onClick={keep}>Keep in my saved answers</button>
      <Message text={error}/>
    </div>
  </form>;
}

// A menu the scan read: one radio button per option the form showed, the answer is the one picked.
function RadioJobQuestionRow({ q, onState }: { q: JobQuestion; onState: (s: AutopilotState) => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    const r = await jsonPost("/api/autopilot/answer-for-job", { posting_id: q.posting_id, id: q.id, value });
    setBusy(false);
    if (r.ok) onState(r.state); else setError(r.message || Object.values(r.errors).join(" "));
  }
  return <form onSubmit={save} noValidate className="ap-question">
    {q.section && <small className="ap-section">{q.section}</small>}
    <fieldset>
      <legend>{q.label}</legend>
      <small>Answer for this job only</small>
      {q.options.map((o) => <label key={o} className="ap-choice">
        <input type="radio" name={`ap-jq-${q.posting_id}-${q.id}`} checked={value === o} onChange={() => setValue(o)}/> {o}
      </label>)}
    </fieldset>
    <div className="setup-actions">
      <button type="submit" disabled={busy || !value}>{busy ? "Saving…" : "Answer for this job"}</button>
      <Message text={error}/>
    </div>
  </form>;
}

function SingleJobQuestionRow({ q, onState }: { q: JobQuestion; onState: (s: AutopilotState) => void }) {
  const [value, setValue] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const options = q.options.length > 0 ? q.options : q.kind === "yesno" ? ["Yes", "No"] : [];
  const inputId = `ap-jq-${q.posting_id}-${q.id.replace(/[^a-z0-9]+/gi, "-")}`;
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    const r = await jsonPost("/api/autopilot/answer-for-job", { posting_id: q.posting_id, id: q.id, value });
    setBusy(false);
    if (r.ok) onState(r.state); else setError(r.message || Object.values(r.errors).join(" "));
  }
  return <form onSubmit={save} noValidate className="ap-question">
    <div>
      {q.section && <small className="ap-section">{q.section}</small>}
      <label htmlFor={inputId}>{q.label}</label>
      <small>Answer for this job only</small>
    </div>
    <div className="setup-actions">
      {options.length > 0
        ? <select id={inputId} value={value} onChange={(e) => setValue(e.target.value)}>
            <option value="">Choose</option>
            {options.map((o) => <option key={o} value={o}>{o}</option>)}
          </select>
        : <input id={inputId} type="text" value={value} maxLength={300} onChange={(e) => setValue(e.target.value)}/>}
      <button type="submit" disabled={busy || !value.trim()}>{busy ? "Saving…" : "Answer for this job"}</button>
      <Message text={error}/>
    </div>
  </form>;
}

// A multi-select: one checkbox per option the form showed; the answer is the list of the ones ticked.
function MultiJobQuestionRow({ q, onState }: { q: JobQuestion; onState: (s: AutopilotState) => void }) {
  const [picked, setPicked] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const toggle = (o: string) => setPicked((p) => (p.includes(o) ? p.filter((x) => x !== o) : [...p, o]));
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    // Sent in the form's own order, so the saved list reads the way the menu does.
    const value = q.options.filter((o) => picked.includes(o));
    const r = await jsonPost("/api/autopilot/answer-for-job", { posting_id: q.posting_id, id: q.id, value });
    setBusy(false);
    if (r.ok) onState(r.state); else setError(r.message || Object.values(r.errors).join(" "));
  }
  return <form onSubmit={save} noValidate className="ap-question">
    {q.section && <small className="ap-section">{q.section}</small>}
    <fieldset>
      <legend>{q.label}</legend>
      <small>Answer for this job only. Tick every option that applies.</small>
      {q.options.map((o) => <label key={o} className="ap-choice">
        <input type="checkbox" checked={picked.includes(o)} onChange={() => toggle(o)}/> {o}
      </label>)}
    </fieldset>
    <div className="setup-actions">
      <button type="submit" disabled={busy || picked.length === 0}>{busy ? "Saving…" : "Answer for this job"}</button>
      <Message text={error}/>
    </div>
  </form>;
}

function NeedsSection({ state, onState, bank, onBank }: { state: AutopilotState; onState: (s: AutopilotState) => void } & BankProps) {
  return <Section id="ap-needs" title="Needs you" intro="The tool could not finish these on its own. Each one needs a quick look from you.">
    {state.needs_you.length === 0 ? <p className="step-note">Nothing needs you right now.</p> :
      <ul className="ap-list">
        {state.needs_you.map((n) => <li key={n.posting_id}>
          <div>
            <strong>{n.company}</strong> <span>{n.title}</span>
            <ul className="ap-todo">{n.items.map((t) => <li key={t}>{t}</li>)}</ul>
            {(state.job_questions ?? []).filter((q) => String(q.posting_id) === String(n.posting_id))
              .map((q) => <JobQuestionRow key={q.id} q={q} bank={bank} onBank={onBank} onState={onState}/>)}
          </div>
          {n.url && <a href={n.url} target="_blank" rel="noreferrer" aria-label={`Open the posting for ${n.company}, ${n.title}`}>Open the posting</a>}
        </li>)}
      </ul>}
  </Section>;
}

function AnswerBankSection({ bank, onBank }: BankProps) {
  const [error, setError] = useState("");
  async function remove(id: number) {
    setError("");
    const r = await bankCall(`/api/autopilot/bank/${id}`, { method: "DELETE" });
    if (r.ok) onBank(r.bank); else setError(r.message);
  }
  if (bank.length === 0) return null;
  return <Section id="ap-bank" title="Saved answers"
    intro="Your own answers to questions many forms ask. They only fill a box on this page; you choose to save one for each job.">
    <ul className="ap-list">{bank.map((b) => <li key={b.id}>
      <div><strong>{b.title}</strong><small>{b.text.length > 140 ? `${b.text.slice(0, 140)}…` : b.text}</small></div>
      <button type="button" onClick={() => remove(b.id)} aria-label={`Delete the saved answer ${b.title}`}>Delete</button>
    </li>)}</ul>
    <Message text={error}/>
  </Section>;
}

function AutoSendSection({ state, onState }: { state: AutopilotState; onState: (s: AutopilotState) => void }) {
  const [mode, setMode] = useState<"click" | "handoff">(state.submit === "click" ? "click" : "handoff");
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const ready = state.dry_runs.done >= state.dry_runs.needed;

  async function turnOn() {
    setBusy(true); setError("");
    const date = new Date().toISOString().slice(0, 10);
    const statement = `I looked at my practice runs and every answer is true about me. Confirmed on ${date}.`;
    const r = await jsonPost("/api/autopilot/arm", { submit: mode, statement });
    setBusy(false);
    if (r.ok) { onState(r.state); setConfirmed(false); } else setError(r.message || Object.values(r.errors).join(" "));
  }
  async function turnOff() {
    setBusy(true); setError("");
    const r = await jsonPost("/api/autopilot/disarm");
    setBusy(false);
    if (r.ok) onState(r.state); else setError(r.message || Object.values(r.errors).join(" "));
  }

  return <Section id="ap-send" title="Turn on auto-send">
    {state.armed && <div className="jobs-status" role="status">
      <p>Auto-send is on{state.armed_at ? ` since ${state.armed_at.slice(0, 10)}` : ""}.
        {" "}{state.submit === "click" ? "It sends applications for you." : "It fills applications and waits for you to press Send."}</p>
    </div>}
    {!state.armed && !ready && <p className="step-note" id="ap-send-lock">
      Finish {state.dry_runs.needed} practice runs first. You have done {state.dry_runs.done}.</p>}
    <fieldset className="setup-radios" disabled={!ready && !state.armed}>
      <legend>What should it do</legend>
      <label className="choice"><input type="radio" name="ap-mode" checked={mode === "click"} onChange={() => setMode("click")}/>Send applications for me</label>
      <label className="choice"><input type="radio" name="ap-mode" checked={mode === "handoff"} onChange={() => setMode("handoff")}/>Fill them and let me press Send</label>
    </fieldset>
    {!state.armed && <>
      <label className="choice">
        <input type="checkbox" checked={confirmed} disabled={!ready} required onChange={(e) => setConfirmed(e.target.checked)}/>
        I looked at my practice runs and every answer is true about me
      </label>
    </>}
    <div className="setup-actions">
      {!state.armed && <button type="button" className="primary" onClick={turnOn}
        disabled={!ready || !confirmed || busy} aria-describedby={!ready ? "ap-send-lock" : undefined}>Turn on auto-send</button>}
      {state.armed && <button type="button" onClick={turnOff} disabled={busy}>Turn off</button>}
      <Message text={error}/>
    </div>
  </Section>;
}

function LimitsSection({ state, onState }: { state: AutopilotState; onState: (s: AutopilotState) => void }) {
  const [daily, setDaily] = useState(String(state.caps.daily));
  const [perCompany, setPerCompany] = useState(String(state.caps.per_company_30d));
  const [errors, setErrors] = useState<Errors>({});
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const maxDaily = state.caps.max_daily || 100;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErrors({}); setMessage(""); setSaved(false);
    const r = await jsonPost("/api/autopilot/caps", { daily: Number(daily), per_company_30d: Number(perCompany) });
    setBusy(false);
    if (r.ok) { setSaved(true); onState(r.state); } else { setErrors(r.errors); setMessage(r.message); }
  }
  const unknown = Object.entries(errors).filter(([k]) => k !== "daily" && k !== "per_company_30d").map(([, v]) => v).join(" ");

  return <Section id="ap-limits" title="Limits">
    <form onSubmit={submit} noValidate>
      <div className="setup-grid">
        <div className="setup-field">
          <label htmlFor="ap-daily">Applications per day</label>
          <input id="ap-daily" type="number" min={1} max={maxDaily} value={daily}
            aria-invalid={errors.daily ? true : undefined}
            aria-describedby={`ap-daily-hint${errors.daily ? " ap-daily-error" : ""}`}
            onChange={(e) => setDaily(e.target.value)}/>
          <small id="ap-daily-hint">From 1 to {maxDaily}. A steady number looks more natural.</small>
          {errors.daily && <small className="field-error" id="ap-daily-error">{errors.daily}</small>}
        </div>
        <div className="setup-field">
          <label htmlFor="ap-company">Applications per company each month</label>
          <input id="ap-company" type="number" min={1} max={3} value={perCompany}
            aria-invalid={errors.per_company_30d ? true : undefined}
            aria-describedby={`ap-company-hint${errors.per_company_30d ? " ap-company-error" : ""}`}
            onChange={(e) => setPerCompany(e.target.value)}/>
          <small id="ap-company-hint">From 1 to 3.</small>
          {errors.per_company_30d && <small className="field-error" id="ap-company-error">{errors.per_company_30d}</small>}
        </div>
      </div>
      <div className="setup-actions">
        <button type="submit" className="primary" disabled={busy}>{busy ? "Saving…" : "Save limits"}</button>
        {saved && !busy && <span className="saved-note" role="status">Saved</span>}
        <Message text={unknown || message}/>
      </div>
    </form>
  </Section>;
}

function ScheduleSection({ state, onState }: { state: AutopilotState; onState: (s: AutopilotState) => void }) {
  const [enabled, setEnabled] = useState(state.schedule.enabled);
  const [time, setTime] = useState(state.schedule.time || "19:00");
  const [errors, setErrors] = useState<Errors>({});
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setErrors({}); setMessage(""); setSaved(false);
    const r = await jsonPost("/api/autopilot/schedule", { enabled, time });
    setBusy(false);
    if (r.ok) { setSaved(true); onState(r.state); } else { setErrors(r.errors); setMessage(r.message); }
  }
  const timeError = errors.time;
  const other = Object.entries(errors).filter(([k]) => k !== "time").map(([, v]) => v).join(" ");
  const { installed, how } = state.schedule;

  return <Section id="ap-schedule" title="Run every day">
    <form onSubmit={submit} noValidate>
      <label className="choice">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)}/>
        Run every day
      </label>
      <div className="setup-field ap-time">
        <label htmlFor="ap-time">Time</label>
        <input id="ap-time" type="time" value={time} aria-invalid={timeError ? true : undefined}
          aria-describedby={`ap-time-hint${timeError ? " ap-time-error" : ""}`} onChange={(e) => setTime(e.target.value)}/>
        <small id="ap-time-hint">Your computer must be on and awake at this time; Chrome will open by itself.</small>
        {timeError && <small className="field-error" id="ap-time-error">{timeError}</small>}
      </div>
      <p className="step-note" role="status">
        {installed ? `${HOW[how] || "Scheduled"}.` : "Not scheduled yet."}
      </p>
      <div className="setup-actions">
        <button type="submit" className="primary" disabled={busy}>{busy ? "Saving…" : "Save schedule"}</button>
        {saved && !busy && <span className="saved-note" role="status">Saved</span>}
        <Message text={other || message}/>
      </div>
    </form>
  </Section>;
}

function TodaySection({ state }: { state: AutopilotState }) {
  return <Section id="ap-today" title="Today">
    <p className="jobs-counts">Sent today: {state.today.submitted} · Needs you: {state.needs_you.length}</p>
  </Section>;
}

export function Autopilot() {
  const [state, setState] = useState<AutopilotState | null>(null);
  const [loadError, setLoadError] = useState("");
  const update = useCallback((s: AutopilotState) => setState(s), []);
  const [bank, setBank] = useState<BankAnswer[]>([]);
  const running = state?.run.state === "running";

  useEffect(() => {
    let live = true;
    call("/api/autopilot").then((r) => {
      if (!live) return;
      if (r.ok) setState(r.state); else setLoadError(r.message || "Could not load this page.");
    });
    return () => { live = false; };
  }, []);

  useEffect(() => {
    let live = true;
    bankCall("/api/autopilot/bank").then((r) => { if (live && r.ok) setBank(r.bank); });
    return () => { live = false; };
  }, []);

  useEffect(() => {
    if (!running) return;
    let live = true;
    const timer = setInterval(async () => {
      const r = await call("/api/autopilot");
      if (live && r.ok) setState(r.state);
    }, 3000);
    return () => { live = false; clearInterval(timer); };
  }, [running]);

  return <>
    <header className="page-header"><div><h1>Autopilot</h1>
      <span>Practice first, check the results, then let it apply for you.</span></div></header>
    {loadError && <div className="health-warning" role="alert">{loadError}</div>}
    {!state && !loadError && <div className="loading">Loading…</div>}
    {state && <div className="setup-steps">
      <PracticeSection state={state} onState={update}/>
      <CheckSection state={state}/>
      <QuestionsSection state={state} onState={update}/>
      <NeedsSection state={state} onState={update} bank={bank} onBank={setBank}/>
      <AnswerBankSection bank={bank} onBank={setBank}/>
      <AutoSendSection key={state.armed ? "on" : "off"} state={state} onState={update}/>
      <LimitsSection state={state} onState={update}/>
      <ScheduleSection state={state} onState={update}/>
      <TodaySection state={state}/>
    </div>}
  </>;
}
