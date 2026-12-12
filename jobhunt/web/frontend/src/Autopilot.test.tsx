import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Autopilot, type AutopilotState } from "./Autopilot";

const base: AutopilotState = {
  armed: false, armed_at: "", submit: "handoff",
  dry_runs: { done: 3, needed: 10 },
  caps: { daily: 25, per_company_30d: 3, max_daily: 100 },
  today: { submitted: 0, parked: 0 },
  run: { state: "idle", kind: "", message: "", started_at: "", finished_at: "" },
  schedule: { enabled: false, time: "19:00", installed: false, how: "" },
  recent: [
    { posting_id: 1, company: "Acme", title: "Analyst intern", outcome: "dry_run", reason: "", screenshot: "data/autoapply/shots/a b.png", at: "2026-12-01" },
    { posting_id: 2, company: "Globex", title: "Designer", outcome: "submitted", reason: "", screenshot: "", at: "2026-12-02" },
  ],
  needs_you: [{ posting_id: 3, company: "Initech", title: "Intern", url: "https://example.com/p", items: ["Answer: Do you have a driver license?", "Solve the CAPTCHA on the form"] }],
};
const ready: AutopilotState = { ...base, dry_runs: { done: 10, needed: 10 } };
const json = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("Autopilot", () => {
  it("renders from state", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, base)));
    render(<Autopilot/>);
    expect(await screen.findByText("3 of 10 practice runs done")).toBeInTheDocument();
    expect(screen.getByText("Acme")).toBeInTheDocument();
    expect(screen.getByText("Practice: filled, not sent")).toBeInTheDocument();
    expect(screen.getByText("Sent")).toBeInTheDocument();
    expect(screen.getByText("Answer: Do you have a driver license?")).toBeInTheDocument();
    expect(screen.getByText("Solve the CAPTCHA on the form")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Open the posting/ })).toHaveAttribute("href", "https://example.com/p");
    expect(screen.getByText(/Your computer must be on and awake/)).toBeInTheDocument();
  });

  it("disables turn-on under 10 practice runs", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, base)));
    render(<Autopilot/>);
    const btn = await screen.findByRole("button", { name: "Turn on auto-send" });
    expect(btn).toBeDisabled();
    expect(screen.getByLabelText(/I looked at my practice runs/)).toBeDisabled();
  });

  it("disables turn-on while the checkbox is unticked, then arms with the contract body", async () => {
    const fetchMock = vi.fn((url: string, _init?: RequestInit) => Promise.resolve(
      url === "/api/autopilot/arm" ? json(200, { ...ready, armed: true, submit: "click" }) : json(200, ready)));
    vi.stubGlobal("fetch", fetchMock);
    render(<Autopilot/>);
    const btn = await screen.findByRole("button", { name: "Turn on auto-send" });
    expect(btn).toBeDisabled();
    fireEvent.click(screen.getByLabelText("Send applications for me"));
    fireEvent.click(screen.getByLabelText(/I looked at my practice runs/));
    expect(btn).toBeEnabled();
    fireEvent.click(btn);
    expect(await screen.findByRole("button", { name: "Turn off" })).toBeInTheDocument();
    const call = fetchMock.mock.calls.find((c) => c[0] === "/api/autopilot/arm")!;
    const body = JSON.parse((call[1] as RequestInit).body as string);
    expect(body.submit).toBe("click");
    expect(body.statement).toMatch(/^I looked at my practice runs and every answer is true about me\. Confirmed on \d{4}-\d{2}-\d{2}\.$/);
  });

  it("shows Turn off when armed and posts disarm", async () => {
    const fetchMock = vi.fn((url: string) => Promise.resolve(
      url === "/api/autopilot/disarm" ? json(200, ready) : json(200, { ...ready, armed: true, armed_at: "2026-12-05T10:00:00" })));
    vi.stubGlobal("fetch", fetchMock);
    render(<Autopilot/>);
    fireEvent.click(await screen.findByRole("button", { name: "Turn off" }));
    expect(await screen.findByRole("button", { name: "Turn on auto-send" })).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledWith("/api/autopilot/disarm", { method: "POST" });
  });

  it("polls while running and stops when the run finishes", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const running = { ...base, run: { ...base.run, state: "running" as const, kind: "practice" as const } };
    let n = 0;
    const fetchMock = vi.fn(() => Promise.resolve(json(200, ++n >= 3 ? { ...base, run: { ...base.run, state: "done" as const, kind: "practice" as const } } : running)));
    vi.stubGlobal("fetch", fetchMock);
    render(<Autopilot/>);
    await screen.findByText(/Practice is running/);
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    await screen.findByText("Practice finished.");
    const calls = fetchMock.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(12000); });
    expect(fetchMock.mock.calls.length).toBe(calls);
  });

  it("shows a caps 422 inline", async () => {
    vi.stubGlobal("fetch", vi.fn((url: string) => Promise.resolve(
      url === "/api/autopilot/caps" ? json(422, { errors: { daily: "Pick a number from 1 to 100." } }) : json(200, base))));
    render(<Autopilot/>);
    fireEvent.change(await screen.findByLabelText("Applications per day"), { target: { value: "500" } });
    fireEvent.click(screen.getByRole("button", { name: "Save limits" }));
    const err = await screen.findByText("Pick a number from 1 to 100.");
    expect(err.id).toBe("ap-daily-error");
    expect(screen.getByLabelText("Applications per day").getAttribute("aria-describedby")).toContain("ap-daily-error");
  });

  it("links screenshots using the path from recent", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, base)));
    render(<Autopilot/>);
    const link = await screen.findByRole("link", { name: /See the filled form/ });
    expect(link).toHaveAttribute("href", "/api/autopilot/screenshot?path=" + encodeURIComponent("data/autoapply/shots/a b.png"));
    await waitFor(() => expect(screen.getAllByRole("link", { name: /See the filled form/ })).toHaveLength(1));
  });

  it("lists questions, saves an answer with the contract body and shows the new state", async () => {
    const withQ: AutopilotState = { ...base, questions: [
      { id: "onsite_ok", label: "Are you open to working in person in an office?", key: "onsite_ok", kind: "yesno", blocks: 2, companies: ["Acme", "Beta"] },
      { id: "notice_period", label: "What is your notice period?", key: "notice_period", kind: "text", blocks: 0, companies: [] },
    ] };
    const fetchMock = vi.fn((url: string, _init?: RequestInit) => Promise.resolve(
      url === "/api/autopilot/answer" ? json(200, { ...withQ, questions: [withQ.questions![1]] }) : json(200, withQ)));
    vi.stubGlobal("fetch", fetchMock);
    render(<Autopilot/>);
    expect(await screen.findByText("Holding up 2 applications: Acme, Beta")).toBeInTheDocument();
    expect(screen.getByText("Many forms ask this")).toBeInTheDocument();
    const yes = screen.getByLabelText("Are you open to working in person in an office?");
    const save = screen.getAllByRole("button", { name: "Save" })[0];
    expect(save).toBeDisabled();
    fireEvent.change(yes, { target: { value: "Yes" } });
    fireEvent.click(save);
    await waitFor(() => expect(screen.queryByText(/Are you open to working in person/)).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find((c) => c[0] === "/api/autopilot/answer")!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({ id: "onsite_ok", value: "Yes" });
  });

  it("answers a job-specific question for that job only, from the form's own options", async () => {
    const label = "What is your top location preference?";
    const withJq: AutopilotState = { ...base, job_questions: [
      { posting_id: 3, company: "Initech", title: "Intern", id: "custom:what is your top location preference", label, kind: "choice", options: ["Costa Mesa, CA", "Fort Collins, CO"] },
      { posting_id: 99, company: "Other", title: "Other", id: "custom:x", label: "Elsewhere question", kind: "text", options: [] }] };
    const fetchMock = vi.fn((url: string, _init?: RequestInit) => Promise.resolve(
      url === "/api/autopilot/answer-for-job" ? json(200, { ...withJq, job_questions: [] }) : json(200, withJq)));
    vi.stubGlobal("fetch", fetchMock);
    render(<Autopilot/>);
    const menu = await screen.findByLabelText(label);
    expect(screen.queryByText("Elsewhere question")).not.toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Fort Collins, CO" })).toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Answer for this job" });
    expect(save).toBeDisabled();
    fireEvent.change(menu, { target: { value: "Fort Collins, CO" } });
    fireEvent.click(save);
    await waitFor(() => expect(screen.queryByLabelText(label)).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find((c) => c[0] === "/api/autopilot/answer-for-job")!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual(
      { posting_id: 3, id: "custom:what is your top location preference", value: "Fort Collins, CO" });
  });

  it("shows a multi-select's captured options as checkboxes and saves the ticked ones as a list", async () => {
    const label = "In what cities are you available to work?";
    const withJq: AutopilotState = { ...base, job_questions: [
      { posting_id: 3, company: "Initech", title: "Intern", id: "custom:cities", label, kind: "choice", multi: true,
        options: ["Atlanta", "Austin", "None of the above"] }] };
    const fetchMock = vi.fn((url: string, _init?: RequestInit) => Promise.resolve(
      url === "/api/autopilot/answer-for-job" ? json(200, { ...withJq, job_questions: [] }) : json(200, withJq)));
    vi.stubGlobal("fetch", fetchMock);
    render(<Autopilot/>);
    const group = await screen.findByRole("group", { name: label });
    expect(group).toBeInTheDocument();
    expect(within(group).getAllByRole("checkbox")).toHaveLength(3);
    expect(screen.queryByRole("option")).not.toBeInTheDocument();
    const save = screen.getByRole("button", { name: "Answer for this job" });
    expect(save).toBeDisabled();
    fireEvent.click(screen.getByLabelText("Austin"));
    fireEvent.click(screen.getByLabelText("Atlanta"));
    fireEvent.click(save);
    await waitFor(() => expect(screen.queryByRole("group", { name: label })).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find((c) => c[0] === "/api/autopilot/answer-for-job")!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual(
      { posting_id: 3, id: "custom:cities", value: ["Atlanta", "Austin"] });
  });

  it("shows a menu the scan read as radio buttons and saves the one picked", async () => {
    const label = "Are you legally authorised to work full-time in the country where this job is based?";
    const options = ["No", "No, but I will be in the future", "Yes"];
    const withJq: AutopilotState = { ...base, job_questions: [
      { posting_id: 3, company: "Initech", title: "Intern", id: "custom:auth", label, kind: "choice", menu: true, options }] };
    const fetchMock = vi.fn((url: string, _init?: RequestInit) => Promise.resolve(
      url === "/api/autopilot/answer-for-job" ? json(200, { ...withJq, job_questions: [] }) : json(200, withJq)));
    vi.stubGlobal("fetch", fetchMock);
    render(<Autopilot/>);
    const group = await screen.findByRole("group", { name: label });
    expect(within(group).getAllByRole("radio")).toHaveLength(3);
    const save = screen.getByRole("button", { name: "Answer for this job" });
    expect(save).toBeDisabled();
    fireEvent.click(screen.getByLabelText("No, but I will be in the future"));
    fireEvent.click(save);
    await waitFor(() => expect(screen.queryByRole("group", { name: label })).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find((c) => c[0] === "/api/autopilot/answer-for-job")!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual(
      { posting_id: 3, id: "custom:auth", value: "No, but I will be in the future" });
  });

  it("shows the group heading above a question", async () => {
    const label = "Do you hold an active security clearance?";
    const withJq: AutopilotState = { ...base, job_questions: [
      { posting_id: 3, company: "Initech", title: "Intern", id: "custom:c", label, kind: "choice", multi: true, section: "Work eligibility",
        options: ["Yes", "No"] },
      { posting_id: 3, company: "Initech", title: "Intern", id: "custom:d", label: "Anything else?", kind: "text", section: "Other details", options: [] }] };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, withJq)));
    render(<Autopilot/>);
    const heading = await screen.findByText("Work eligibility");
    expect(heading.compareDocumentPosition(screen.getByRole("group", { name: label }))
      & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    const other = screen.getByText("Other details");
    expect(other.compareDocumentPosition(screen.getByLabelText("Anything else?"))
      & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it("keeps a free-text box for a question with no captured options", async () => {
    const label = "Which terms are you available?";
    const withJq: AutopilotState = { ...base, job_questions: [
      { posting_id: 3, company: "Initech", title: "Intern", id: "custom:terms", label, kind: "text", options: [] }] };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, withJq)));
    render(<Autopilot/>);
    expect(await screen.findByLabelText(label)).toHaveAttribute("type", "text");
    expect(screen.queryByRole("group", { name: label })).not.toBeInTheDocument();
  });

  it("shows a refusal from the server beside the question", async () => {
    const withQ: AutopilotState = { ...base, questions: [
      { id: "custom:do you hold a clearance", label: "Do you hold a clearance?", key: "", kind: "yesno", blocks: 1, companies: ["Acme"] }] };
    vi.stubGlobal("fetch", vi.fn((url: string) => Promise.resolve(
      url === "/api/autopilot/answer" ? json(400, { error: "Answer this one on the form yourself: it is a consent or legal statement." }) : json(200, withQ))));
    render(<Autopilot/>);
    fireEvent.change(await screen.findByLabelText("Do you hold a clearance?"), { target: { value: "No" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("on the form yourself");
  });

  it("hides the practice button while auto-send is armed", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, { ...ready, armed: true, submit: "click" })));
    render(<Autopilot/>);
    expect(await screen.findByRole("button", { name: "Turn off" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /practice applications/ })).not.toBeInTheDocument();
    expect(screen.getByText("10 of 10 practice runs done")).toBeInTheDocument();
  });

  it("shows a blocked practice run as a short plain list, not the engine's reason", async () => {
    const raw = "required field needs a human: Current Street Address \u2731 (no stored answer for 'address_street')";
    const items = ["Answer: Current Street Address", "Answer on the form: Have you ever worked at Gopuff?"];
    const state = { ...base, recent: [{ posting_id: 5, company: "Gopuff", title: "Associate", outcome: "parked" as const, reason: raw, items, screenshot: "", at: "2026-12-02" }] };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, state)));
    render(<Autopilot/>);
    expect(await screen.findByText("Answer on the form: Have you ever worked at Gopuff?")).toBeInTheDocument();
    expect(screen.getByText("Answer: Current Street Address")).toBeInTheDocument();
    expect(screen.queryByText(/no stored answer/)).not.toBeInTheDocument();
    expect(document.body.textContent).not.toContain("\u2731");
  });

  it("caps a long check-its-work list at five lines", async () => {
    const items = ["a", "b", "c", "d", "e", "f", "g"].map((x) => `Answer: question ${x}`);
    const state = { ...base, recent: [{ posting_id: 6, company: "Big", title: "Role", outcome: "parked" as const, reason: "x", items, screenshot: "", at: "2026-12-02" }] };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, state)));
    render(<Autopilot/>);
    expect(await screen.findByText("Answer: question e")).toBeInTheDocument();
    expect(screen.queryByText("Answer: question f")).not.toBeInTheDocument();
    expect(screen.getByText("and 2 more")).toBeInTheDocument();
  });

  it("shows one line when practice finishes, and says how many ran and why it stopped", async () => {
    const message = "Ran 1. 4 skipped: already practised at that company. 1 of 10 practice runs done. Find more jobs or widen your cities to practise more.";
    const done = { ...base, run: { ...base.run, state: "done" as const, kind: "practice" as const, message } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, done)));
    render(<Autopilot/>);
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.queryByText("Practice finished.")).not.toBeInTheDocument();
    expect(screen.getAllByRole("status")[0].querySelectorAll("p")).toHaveLength(1);
  });
});
