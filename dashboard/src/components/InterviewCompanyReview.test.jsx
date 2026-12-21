import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { InterviewCompanyReview } from "./InterviewCompanyReview.jsx";
import { captureLayout } from "../test/captureLayout.js";

// AI Mail Review's queue of interviews booked without a company. Invented
// names and mail only.

const waiting = (id, extra = {}) => ({
  booking_id: id, candidate_name: "Ravi Kumar", date: "2026-12-15", time: "15:00", round: "L1", stored: "",
  booked_from: "email", screenshot: "", proposed: "", source: "", recruiter: "Kforce",
  reason: "sent by Kforce, a recruiting agency, which does not name its client", suggestions: [],
  email: { subject: "Screening call - Java Developer", sender_name: "Meera Shah", sender_email: "meera@kforce.example",
    sent_at: "2026-12-14T10:00:00Z", calendar_title: "" },
  ...extra,
});

let state;
let posts;
let refusal;

beforeEach(() => {
  state = { pending: [waiting("b1")], recorded: [] };
  posts = [];
  refusal = "";
  vi.stubGlobal("fetch", vi.fn(async (url, options = {}) => {
    if (options.method !== "POST") return { ok: true, json: async () => ({ status: "ok", ...state }) };
    posts.push({ url: url.replace(/^.*\/api\//, "/api/"), body: JSON.parse(options.body) });
    if (refusal) return { ok: false, json: async () => ({ detail: refusal }) };
    state = url.endsWith("/undo") ? { pending: [waiting("b1")], recorded: [] } : {
      pending: [],
      recorded: [{ booking_id: "b1", candidate_name: "Ravi Kumar", date: "2026-12-15", time: "15:00",
        company: posts.at(-1).body.company, recorded_by: "admin", recorded_at: "2026-12-21T10:00:00Z", can_undo: true }],
    };
    return { ok: true, json: async () => ({ status: "ok" }) };
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const card = () => screen.findByRole("region", { name: "Interviews without a hiring company" });

describe("Interviews without a company", () => {
  it("shows each interview with its mail, the agency that wrote it and why it settles nothing", async () => {
    render(<InterviewCompanyReview />);
    const region = await card();
    expect(within(region).getByText("1 interview waiting")).toBeTruthy();
    const item = region.querySelector(".sot-relations-item").textContent;
    expect(item).toContain("Ravi Kumar · 15 December 2026 · 3:00 PM · L1");
    expect(item).toContain("Screening call - Java Developer from Meera Shah <meera@kforce.example>");
    expect(item).toContain("sent by Kforce, a recruiting agency, which does not name its client");
    expect(item).not.toContain("Booked with");
    // Nothing is offered as the answer when nothing was found.
    expect(within(region).getByRole("button", { name: "Record" }).disabled).toBe(true);
  });

  it.each([["Contract", "no company", "which is not a company"], ["Kforce", "a recruiting agency", "a recruiting agency"]])(
    "says what is wrong with a booking that holds %s", async (stored, storedIs, says) => {
      state.pending = [waiting("b1", { stored, stored_is: storedIs })];
      render(<InterviewCompanyReview />);
      expect((await card()).textContent).toContain(`Booked with “${stored}”, ${says}`);
    });

  it("records the company a person types, and undoes it", async () => {
    render(<InterviewCompanyReview />);
    fireEvent.change(await screen.findByLabelText("Hiring company for Ravi Kumar"), { target: { value: "Fabrikam Bank" } });
    fireEvent.click(screen.getByRole("button", { name: "Record" }));
    await waitFor(() => expect(screen.getByText("None waiting")).toBeTruthy());
    expect(posts).toEqual([{ url: "/api/mail-monitoring/company-review/b1", body: { company: "Fabrikam Bank", evidence: "" } }]);
    fireEvent.click(screen.getByRole("button", { name: "Undo Fabrikam Bank for Ravi Kumar" }));
    await waitFor(() => expect(screen.getByText("1 interview waiting")).toBeTruthy());
    expect(posts[1].url).toBe("/api/mail-monitoring/company-review/b1/undo");
  });

  it("offers what the evidence names as one click, and a hint only as text to confirm", async () => {
    state.pending = [
      waiting("b1", { proposed: "iOPEX Technologies", source: "subject", recruiter: "", reason: "" }),
      waiting("b2", { candidate_name: "Asha Rao", suggestions: ["Contoso Realty"] }),
    ];
    render(<InterviewCompanyReview />);
    fireEvent.click(await screen.findByRole("button", { name: "Contoso Realty" }));
    expect(posts).toEqual([]);
    expect(screen.getByLabelText("Hiring company for Asha Rao").value).toBe("Contoso Realty");
    fireEvent.click(screen.getByRole("button", { name: "Record iOPEX Technologies" }));
    await waitFor(() => expect(posts).toEqual([
      { url: "/api/mail-monitoring/company-review/b1", body: { company: "iOPEX Technologies", evidence: "subject" } }]));
  });

  it("says why an answer was refused and keeps the interview waiting", async () => {
    refusal = "Kforce is a recruiting agency. Enter the company it is hiring for, or leave this waiting.";
    render(<InterviewCompanyReview />);
    fireEvent.change(await screen.findByLabelText("Hiring company for Ravi Kumar"), { target: { value: "Kforce" } });
    fireEvent.click(screen.getByRole("button", { name: "Record" }));
    expect((await screen.findByRole("alert")).textContent).toBe(refusal);
    expect(screen.getByText("1 interview waiting")).toBeTruthy();
  });

  it("lists three at first, and folds away the ones with nothing left to read", async () => {
    state.pending = [
      ...Array.from({ length: 12 }, (_, n) => waiting(`b${n}`)),
      waiting("shot", { email: null, screenshot: "/candidates/shot/attachments/slot_screenshot_proof/p1" }),
      waiting("gone", { email: null, reason: "no email is linked to this booking" }),
    ];
    const { container } = render(<InterviewCompanyReview />);
    const region = await card();
    expect(within(region).getByText("14 interviews waiting")).toBeTruthy();
    const listed = () => region.querySelectorAll(":scope > .sot-relations-list > li").length;
    expect(listed()).toBe(3);
    captureLayout("interview-company-review", container);
    fireEvent.click(within(region).getByRole("button", { name: "Show all 13" }));
    expect(listed()).toBe(13);
    expect(within(region).getByRole("link", { name: "Booking screenshot" }).getAttribute("href")).toMatch(/slot_screenshot_proof\/p1$/);
    const gone = region.querySelector(".sot-company-unsupported");
    expect(gone.open).toBe(false);
    expect(gone.textContent).toContain("No email or screenshot left (1)");
  });

  it("renders nothing when no interview is without a company", async () => {
    state = { pending: [], recorded: [] };
    const { container } = render(<InterviewCompanyReview />);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    await waitFor(() => expect(container.innerHTML).toBe(""));
  });
});
