import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { EmploymentRelationshipsReview, joiningText } from "./EmploymentRelationshipsReview.jsx";

// AI Mail Review's queue of companies Mail Alerts did not merge into an
// employment process because no mail states the tie. Invented names only.

const pendingItem = {
  person_id: "p-ravi", candidate_name: "Ravi Kumar", candidate_email: "ravi@example.com",
  company_key: "contoso electronics", company_name: "Contoso Electronics", mails: 1,
  process_key: "northwind professional services", process_name: "Northwind Professional Services",
  process_label: "Payroll employer: Northwind Professional Services · Client: CCS",
  process_mails: 9, joining_date: "2026-11-17",
  evidence: ["A Northwind Professional Services mail mentions Contoso Electronics without stating how they are related."],
};

let state;
let posts;

beforeEach(() => {
  state = { pending: [pendingItem], decided: [] };
  posts = [];
  vi.stubGlobal("fetch", vi.fn(async (url, options = {}) => {
    if (options.method === "POST") {
      const body = JSON.parse(options.body);
      posts.push({ url, body });
      state = {
        pending: [],
        decided: [{ id: `d${posts.length}`, person_id: body.person_id, member_key: body.member_key, other_key: body.other_key,
          decision: body.decision, decided_by: "admin", decided_at: "2026-12-07T10:00:00Z", candidate_name: "Ravi Kumar",
          member_name: "Contoso Electronics", other_name: "Northwind Professional Services" }, ...state.decided],
      };
      return { ok: true, json: async () => ({ status: "ok" }) };
    }
    return { ok: true, json: async () => ({ status: "ok", ...state }) };
  }));
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Employment relationships to verify", () => {
  it("asks about each unverified company with the process, its joining date and the evidence", async () => {
    render(<EmploymentRelationshipsReview />);
    const card = await screen.findByRole("region", { name: "Employment relationships to verify" });
    expect(within(card).getByText("1 company waiting")).toBeTruthy();
    const item = card.querySelector(".sot-relations-item");
    expect(item.textContent).toContain("Ravi Kumar");
    expect(item.textContent).toContain("Is Contoso Electronics (1 email) part of the employment process Payroll employer: Northwind Professional Services · Client: CCS (9 emails, joining 17 November 2026)?");
    expect(item.querySelector(".sot-relations-evidence").textContent).toContain("without stating how they are related");
  });

  it("records a merge for that pair and shows it among the answers, with an undo", async () => {
    render(<EmploymentRelationshipsReview />);
    fireEvent.click(await screen.findByRole("button", { name: "Same process — merge" }));
    await waitFor(() => expect(screen.getByText("None waiting")).toBeTruthy());
    expect(posts).toEqual([{ url: expect.stringMatching(/\/api\/mail-monitoring\/relationships\/decision$/), body: {
      person_id: "p-ravi", member_key: "contoso electronics", other_key: "northwind professional services", decision: "merge" } }]);
    const answers = document.querySelector(".sot-relations-decided");
    expect(answers.textContent).toContain("Ravi Kumar: Contoso Electronics merged into Northwind Professional Services — admin");
    fireEvent.click(within(answers).getByRole("button", { name: "Undo: keep separate" }));
    await waitFor(() => expect(posts.length).toBe(2));
    expect(posts[1].body.decision).toBe("separate");
    // Only the latest answer for the pair is offered.
    await waitFor(() => expect(document.querySelectorAll(".sot-relations-decided li").length).toBe(1));
    expect(document.querySelector(".sot-relations-decided li").textContent).toContain("kept separate from");
  });

  it("records keep-separate", async () => {
    render(<EmploymentRelationshipsReview />);
    fireEvent.click(await screen.findByRole("button", { name: "Different opportunity — keep separate" }));
    await waitFor(() => expect(posts.length).toBe(1));
    expect(posts[0].body.decision).toBe("separate");
  });

  it("renders nothing while none are waiting and none were answered", async () => {
    state = { pending: [], decided: [] };
    const { container } = render(<EmploymentRelationshipsReview />);
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    await Promise.resolve();
    expect(container.innerHTML).toBe("");
  });

  it("says when an answer was not recorded", async () => {
    render(<EmploymentRelationshipsReview />);
    const button = await screen.findByRole("button", { name: "Same process — merge" });
    fetch.mockImplementationOnce(async () => ({ ok: false, json: async () => ({ detail: "these companies are not this candidate's" }) }));
    fireEvent.click(button);
    expect((await screen.findByRole("alert")).textContent).toBe("these companies are not this candidate's");
  });

  it("writes a stated joining date in words", () => {
    expect(joiningText("2026-11-17")).toBe("17 November 2026");
    expect(joiningText("")).toBe("");
  });
});
