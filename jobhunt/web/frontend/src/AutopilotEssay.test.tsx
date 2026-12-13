import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Autopilot, type AutopilotState } from "./Autopilot";

const label = "Why are you interested in working for Ursa Major?";
const base: AutopilotState = {
  armed: false, armed_at: "", submit: "handoff",
  dry_runs: { done: 3, needed: 10 },
  caps: { daily: 25, per_company_30d: 3, max_daily: 100 },
  today: { submitted: 0, parked: 0 },
  run: { state: "idle", kind: "", message: "", started_at: "", finished_at: "" },
  schedule: { enabled: false, time: "19:00", installed: false, how: "" },
  recent: [],
  needs_you: [{ posting_id: 3, company: "Ursa Major", title: "Intern", url: "", items: [] }],
  job_questions: [{ posting_id: 3, company: "Ursa Major", title: "Intern", id: "custom:why", label, kind: "essay", options: [], max: 500 }],
};
const bank = { answer_bank: [
  { id: 1, title: "Why here", text: "I like hard problems.", companies: [] },
  { id: 2, title: "Old pitch", text: "Globex Corporation is where I want to be.", companies: ["Globex Corporation"] },
] };
const reply = (url: string) =>
  url === "/api/autopilot/bank" ? json(200, bank)
    : url === "/api/autopilot/answer-for-job" ? json(200, { ...base, job_questions: [] }) : json(200, base);
const json = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("essay question with the answer bank", () => {
  it("a saved answer only fills the box; nothing is sent until the student saves it", async () => {
    const fetchMock = vi.fn((url: string, _init?: RequestInit) => Promise.resolve(reply(url)));
    vi.stubGlobal("fetch", fetchMock);
    render(<Autopilot/>);
    const box = await screen.findByLabelText(label) as HTMLTextAreaElement;
    await screen.findByRole("option", { name: "Why here" });
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "1" } });
    expect(box.value).toBe("I like hard problems.");
    expect(fetchMock.mock.calls.some((c) => c[0] === "/api/autopilot/answer-for-job")).toBe(false);
    fireEvent.change(box, { target: { value: "I like hard problems, and I edited this." } });
    fireEvent.click(screen.getByRole("button", { name: "Answer for this job" }));
    await waitFor(() => expect(screen.queryByLabelText(label)).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find((c) => c[0] === "/api/autopilot/answer-for-job")!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual(
      { posting_id: 3, id: "custom:why", value: "I like hard problems, and I edited this." });
  });

  it("warns before saving an answer that names another company, and sends the confirmation only when ticked", async () => {
    const fetchMock = vi.fn((url: string, _init?: RequestInit) => Promise.resolve(reply(url)));
    vi.stubGlobal("fetch", fetchMock);
    render(<Autopilot/>);
    await screen.findByLabelText(label);
    await screen.findByRole("option", { name: "Old pitch" });
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "2" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Globex Corporation");
    const save = screen.getByRole("button", { name: "Answer for this job" });
    expect(save).toBeDisabled();
    fireEvent.click(screen.getByLabelText(/Save it for this job anyway/));
    expect(save).toBeEnabled();
    fireEvent.click(save);
    await waitFor(() => expect(screen.queryByLabelText(label)).not.toBeInTheDocument());
    const call = fetchMock.mock.calls.find((c) => c[0] === "/api/autopilot/answer-for-job")!;
    expect(JSON.parse((call[1] as RequestInit).body as string)).toEqual({
      posting_id: 3, id: "custom:why", value: "Globex Corporation is where I want to be.", confirm_companies: true });
  });
});
