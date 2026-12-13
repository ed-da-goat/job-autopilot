import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { Setup, type SetupState } from "./Setup";

const base: SetupState = {
  steps: { profile: false, resume: false, search: false, jobs: false },
  complete: false,
  profile: {
    full_name: "", preferred_name: "", email: "", phone: "", city: "", state: "", school: "", degree: "", major: "",
    grad_month: null, grad_year: null, gpa: "", linkedin: "", work_authorization: "", citizenship: "", earliest_start: "",
    gender: "Decline", race_ethnicity: "Decline", hispanic_latino: "Decline", veteran_status: "Decline", disability_status: "Decline",
  },
  resume: { present: false, filename: "", uploaded_at: "", mode: "base", ai_found: false },
  search: { field: "", fields: [], seeking: [], locations: [], remote_ok: false, terms: [] },
  fields: [{ id: "software", label: "Software engineering" }, { id: "finance", label: "Finance" }],
  jobs: { state: "idle", message: "", found: 0, matched: 0, started_at: "", finished_at: "" },
};
const ready: SetupState = { ...base, complete: true, steps: { profile: true, resume: true, search: true, jobs: false } };
const json = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("Setup", () => {
  it("renders all four steps", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, base)));
    render(<Setup/>);
    for (const name of ["About you", "Your resume", "What you're looking for", "Find jobs"]) {
      expect(await screen.findByRole("heading", { name })).toBeInTheDocument();
    }
    expect(screen.getByLabelText("U.S. citizen or permanent resident")).toBeInTheDocument();
    expect(screen.getByLabelText(/GPA/)).toBeInTheDocument();
  });

  it("opens Setup on first run when setup is not complete", async () => {
    vi.stubGlobal("fetch", vi.fn((url: string) => Promise.resolve(
      url === "/api/setup" ? json(200, base) : json(200, {}))));
    render(<App/>);
    expect(await screen.findByRole("heading", { name: "Set up" })).toBeInTheDocument();
  });

  it("sends the profile body and shows a 422 field error", async () => {
    const fetchMock = vi.fn((url: string, init?: RequestInit) => Promise.resolve(
      url === "/api/setup/profile" && init?.method === "POST"
        ? json(422, { errors: { email: "Enter an email address like name@school.edu." } })
        : json(200, base)));
    vi.stubGlobal("fetch", fetchMock);
    render(<Setup/>);
    fireEvent.change(await screen.findByLabelText("Full name"), { target: { value: "Sam Student" } });
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "nope" } });
    fireEvent.change(screen.getByLabelText("Graduation month"), { target: { value: "5" } });
    fireEvent.click(screen.getByLabelText(/Need sponsorship to work/));
    fireEvent.click(screen.getByRole("button", { name: "Save about you" }));
    const error = await screen.findByText("Enter an email address like name@school.edu.");
    const call = fetchMock.mock.calls.find(([u, i]) => u === "/api/setup/profile" && i?.method === "POST")!;
    expect(JSON.parse(call[1]!.body as string)).toMatchObject({
      full_name: "Sam Student", email: "nope", grad_month: 5, work_authorization: "needs_sponsorship",
    });
    expect(screen.getByLabelText("Email")).toHaveAttribute("aria-describedby", error.id);
  });

  it("spells out what No and Yes mean for the disability question", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, base)));
    render(<Setup/>);
    await screen.findByText("Optional. Forms will say 'decline to answer' unless you choose otherwise.");
    const select = screen.getByLabelText("Disability status") as HTMLSelectElement;
    const texts = Array.from(select.options).map((o) => o.textContent);
    expect(texts).toContain("No, I do not have a disability and have not had one in the past");
    expect(Array.from(select.options).map((o) => o.value)).toEqual(["Decline", "No", "Yes"]);
  });

  it("shows the self-identification section defaulting to Decline and sends a chosen answer", async () => {
    const fetchMock = vi.fn((url: string, init?: RequestInit) => Promise.resolve(
      url === "/api/setup/profile" && init?.method === "POST" ? json(422, { errors: {} }) : json(200, base)));
    vi.stubGlobal("fetch", fetchMock);
    render(<Setup/>);
    expect(await screen.findByText("Optional. Forms will say 'decline to answer' unless you choose otherwise.")).toBeInTheDocument();
    for (const name of ["Gender", "Race or ethnicity", "Are you Hispanic or Latino?", "Veteran status", "Disability status"]) {
      expect(screen.getByLabelText(name)).toHaveValue("Decline");
    }
    fireEvent.change(screen.getByLabelText("Gender"), { target: { value: "Male" } });
    fireEvent.click(screen.getByRole("button", { name: "Save about you" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => u === "/api/setup/profile" && i?.method === "POST")).toBe(true));
    const call = fetchMock.mock.calls.find(([u, i]) => u === "/api/setup/profile" && i?.method === "POST")!;
    expect(JSON.parse(call[1]!.body as string)).toMatchObject({ gender: "Male", race_ethnicity: "Decline" });
  });

  it("keeps Find jobs disabled until the first three steps are done", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, base)));
    const { unmount } = render(<Setup/>);
    expect(await screen.findByRole("button", { name: "Find jobs" })).toBeDisabled();
    unmount();
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, ready)));
    render(<Setup/>);
    await waitFor(() => expect(screen.getByRole("button", { name: "Find jobs" })).toBeEnabled());
  });

  it("polls every 3 seconds while running and stops when done", async () => {
    const running = { ...ready, jobs: { ...base.jobs, state: "running" as const, message: "Checking boards", found: 4, matched: 1 } };
    const done = { ...ready, steps: { ...ready.steps, jobs: true }, jobs: { ...running.jobs, state: "done" as const, message: "Finished", found: 20, matched: 6 } };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(json(200, ready))          // initial load
      .mockResolvedValueOnce(json(200, running))        // find-jobs response
      .mockResolvedValueOnce(json(200, running))        // poll 1
      .mockResolvedValue(json(200, done));              // poll 2 and beyond
    vi.stubGlobal("fetch", fetchMock);
    vi.useFakeTimers({ shouldAdvanceTime: true });
    render(<Setup/>);
    const button = await screen.findByRole("button", { name: "Find jobs" });
    await waitFor(() => expect(button).toBeEnabled());
    fireEvent.click(button);
    expect(await screen.findByText("Checking boards")).toBeInTheDocument();
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    expect(await screen.findByText("Finished")).toBeInTheDocument();
    expect(screen.getByText(/Found 20/)).toBeInTheDocument();
    const calls = fetchMock.mock.calls.length;
    await act(async () => { await vi.advanceTimersByTimeAsync(9000); });
    expect(fetchMock.mock.calls.length).toBe(calls);
    expect(within(screen.getByRole("heading", { name: "Find jobs" }).closest("section")!).getByText("Done")).toBeInTheDocument();
  });

  it("shows the finished numbers once, not again as a second line", async () => {
    const message = "Found 36451 postings and 297 look like a fit.";
    const done = { ...ready, steps: { ...ready.steps, jobs: true }, jobs: { ...base.jobs, state: "done" as const, message, found: 36451, matched: 297 } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, done)));
    render(<Setup/>);
    expect(await screen.findByText(message)).toBeInTheDocument();
    expect(screen.queryByText(/Matched to you/)).toBeNull();
  });

  it("offers practice runs once the search has found a fit", async () => {
    const done = { ...ready, jobs: { ...base.jobs, state: "done" as const, message: "Finished", found: 20, matched: 6 } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, done)));
    const open = vi.fn();
    render(<Setup onOpenAutopilot={open}/>);
    fireEvent.click(await screen.findByRole("button", { name: "Next: do practice runs" }));
    expect(open).toHaveBeenCalledTimes(1);
  });

  it("does not offer practice runs when nothing fits", async () => {
    const none = { ...ready, jobs: { ...base.jobs, state: "done" as const, message: "Finished", found: 20, matched: 0 } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, none)));
    render(<Setup onOpenAutopilot={vi.fn()}/>);
    expect(await screen.findByText("Finished")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Next: do practice runs" })).toBeNull();
  });

  it("says resume tailoring is off, even when an AI tool is on the computer", async () => {
    const saved = { ...ready, resume: { present: true, filename: "me.pdf", uploaded_at: "", mode: "base" as const, ai_found: true } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, saved)));
    render(<Setup/>);
    expect(await screen.findByText("Resume tailoring is off, so the tool uses your own resume without changing it. That includes “Send applications for me”.")).toBeInTheDocument();
  });

  it("says resume tailoring is on only for a saved resume in tailor mode", async () => {
    const on = "Resume tailoring is on: with “Fill them and let me press Send”, AI may reword your resume for each job. With “Send applications for me”, your own file is always uploaded.";
    const saved = { ...ready, resume: { present: true, filename: "me.pdf", uploaded_at: "", mode: "tailor" as const, ai_found: true } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, saved)));
    const { unmount } = render(<Setup/>);
    expect(await screen.findByText(on)).toBeInTheDocument();
    unmount();
    // Before an upload, "tailor" is only a default that the upload replaces.
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, { ...base, resume: { ...base.resume, mode: "tailor" } })));
    render(<Setup/>);
    expect(await screen.findByText(/^Resume tailoring is off/)).toBeInTheDocument();
  });

  it("says when the citizenship answer is used", async () => {
    const citizen = { ...base, profile: { ...base.profile, work_authorization: "citizen_or_pr" as const } };
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json(200, citizen)));
    render(<Setup/>);
    expect(await screen.findByText("Defense and space employers ask this. Your answer is only used with “Fill them and let me press Send”, so you can check it first. With “Send applications for me”, those questions are left for you.")).toBeInTheDocument();
  });

  it("puts Setup and Autopilot first and keeps the other pages under More", async () => {
    vi.stubGlobal("fetch", vi.fn((url: string) => Promise.resolve(
      url === "/api/setup" ? json(200, base) : json(200, {}))));
    const { container } = render(<App/>);
    expect(await screen.findByRole("heading", { name: "Set up" })).toBeInTheDocument();
    const items = Array.from(container.querySelector("nav")!.children, (el) => el.textContent);
    expect(items).toEqual(["Setup", "Autopilot", "More", "Today", "Pipeline", "People", "Interviews", "Analytics"]);
    expect(screen.getByText("Job Autopilot")).toBeInTheDocument();
  });
});

describe("Setup cover letter", () => {
  it("shows the optional section with the checkbox off and saves the text", async () => {
    const withLetter: SetupState = { ...base, cover_letter: { template: "", attach: false, placeholders: ["company", "role"], max_chars: 6000 } };
    const fetchMock = vi.fn((url: string, init?: RequestInit) => Promise.resolve(
      url === "/api/setup/cover-letter" && init?.method === "POST" ? json(200, withLetter) : json(200, withLetter)));
    vi.stubGlobal("fetch", fetchMock);
    render(<Setup/>);
    expect(await screen.findByRole("heading", { name: "Cover letter (optional)" })).toBeInTheDocument();
    const box = screen.getByLabelText("Attach my cover letter when a form asks for one") as HTMLInputElement;
    expect(box.checked).toBe(false);
    fireEvent.change(screen.getByLabelText("Your cover letter"), { target: { value: "Dear {{company}}, the {{role}} role." } });
    fireEvent.click(box);
    fireEvent.click(screen.getByRole("button", { name: "Save cover letter" }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => u === "/api/setup/cover-letter" && i?.method === "POST")).toBe(true));
    const call = fetchMock.mock.calls.find(([u, i]) => u === "/api/setup/cover-letter" && i?.method === "POST")!;
    expect(JSON.parse(call[1]!.body as string)).toEqual({ template: "Dear {{company}}, the {{role}} role.", attach: true });
  });

  it("previews the letter and shows a 422 error for an unknown placeholder", async () => {
    const withLetter: SetupState = { ...base, cover_letter: { template: "", attach: false, placeholders: ["company", "role"], max_chars: 6000 } };
    vi.stubGlobal("fetch", vi.fn((url: string, init?: RequestInit) => Promise.resolve(
      url === "/api/setup/cover-letter/preview" ? json(200, { ok: true, text: "Jordan Quill\n\nDear Example Co", lines: 3, error: "" })
        : url === "/api/setup/cover-letter" && init?.method === "POST"
          ? json(422, { errors: { template: "Only {{company}} and {{role}} can be used between double braces." } })
          : json(200, withLetter))));
    render(<Setup/>);
    fireEvent.change(await screen.findByLabelText("Your cover letter"), { target: { value: "Hi {{name}}" } });
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByLabelText("Cover letter preview")).toHaveTextContent("Dear Example Co");
    fireEvent.click(screen.getByRole("button", { name: "Save cover letter" }));
    expect(await screen.findByText("Only {{company}} and {{role}} can be used between double braces.")).toBeInTheDocument();
  });
});
