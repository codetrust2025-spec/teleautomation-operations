import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import PlacementFees from "./PlacementFees.jsx";

// Invented names and amounts.
const ITEMS = [
  {
    candidate_id: "c2", name: "Asha Fakename", reference: "Referrer One", ctc_percentage: 8.33,
    company: "Example Systems", job_title: "Engineer", ctc: null, ctc_source: "",
    due: 0, received: 0, outstanding: 0, status: "needs_ctc",
  },
  {
    candidate_id: "c1", name: "Ravi Fakename", reference: "Referrer One", ctc_percentage: 8.33,
    company: "Example Systems", job_title: "Engineer", ctc: 1200000, ctc_source: "offer_unverified",
    due: 99960, received: 50000, outstanding: 49960, status: "part_paid",
  },
];

function stubFetch() {
  const calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url, init = {}) => {
    calls.push({ url, init });
    if (String(url).endsWith("/candidates/placement-fees")) {
      return { json: async () => ({
        status: "ok", items: ITEMS,
        totals: { due: 99960, received: 50000, outstanding: 49960, needs_ctc: 1, count: 2 },
      }) };
    }
    return { json: async () => ({ status: "ok" }) };
  }));
  return calls;
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Placement fees", () => {
  it("lists each hired candidate with what is due, received and outstanding", async () => {
    stubFetch();
    render(<PlacementFees onClose={() => {}} apiBase="/api" />);
    const row = await screen.findByTestId("placement-fee-c1");
    expect(row.textContent).toContain("₹12,00,000 (offer letter, check it)");
    expect(row.textContent).toContain("₹99,960");
    expect(row.textContent).toContain("₹49,960");
    expect(within(row).getByText("Part paid")).toBeTruthy();
    expect(within(screen.getByTestId("placement-fee-c2")).getByText("Needs CTC")).toBeTruthy();
    expect(screen.getByText("1 need a CTC")).toBeTruthy();
  });

  it("sends only what the admin changed, then reloads", async () => {
    const calls = stubFetch();
    render(<PlacementFees onClose={() => {}} apiBase="/api" />);
    const row = await screen.findByTestId("placement-fee-c2");
    fireEvent.click(within(row).getByRole("button", { name: "Enter CTC" }));
    fireEvent.change(screen.getByLabelText("Yearly CTC in rupees"), { target: { value: "9,00,000" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(calls.filter((c) => c.init.method === "PATCH")).toHaveLength(1));
    const patch = calls.find((c) => c.init.method === "PATCH");
    expect(patch.url).toBe("/api/candidates/c2");
    expect(JSON.parse(patch.init.body)).toEqual({ placement_ctc: "900000" });
    await waitFor(() => expect(calls.filter((c) => c.url.endsWith("/placement-fees"))).toHaveLength(2));
  });

  it("shows the server's refusal instead of closing", async () => {
    const calls = stubFetch();
    fetch.mockImplementation(async (url, init = {}) => {
      calls.push({ url, init });
      if (init.method === "PATCH") return { json: async () => ({ status: "error", message: "Only an admin can change the placement fee." }) };
      return { json: async () => ({ status: "ok", items: ITEMS, totals: { due: 0, received: 0, outstanding: 0, needs_ctc: 0, count: 2 } }) };
    });
    render(<PlacementFees onClose={() => {}} apiBase="" />);
    const row = await screen.findByTestId("placement-fee-c1");
    fireEvent.click(within(row).getByRole("button", { name: "Update" }));
    fireEvent.change(screen.getByLabelText("Placement fee received in rupees"), { target: { value: "99960" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Only an admin can change the placement fee.");
  });
});

describe("Placement CTC in Edit Candidate", () => {
  // Rendered lazily: the module is large and only these tests need it.
  async function renderEdit(isAdmin) {
    const [{ CandidateEditModal }, { ConfirmProvider }] = await Promise.all([
      import("./candidatesModule.jsx"),
      import("../context/ConfirmContext.jsx"),
    ]);
    const onSave = vi.fn(async () => {});
    const row = {
      id: "c1", name: "Ravi Fakename", phone: "9000000801", technology: "Java", reference: "Referrer One",
      stage: "completed", service_type: "profile_service", ctc_percentage: 8.33, expected_payment: 20000,
      payment: 0, balance_due: 20000, payment_proofs: [], placement_ctc: 1200000,
      slot_confirmed: true, date: "2026-11-10",
    };
    render(
      <ConfirmProvider>
        <CandidateEditModal initial={row} onClose={vi.fn()} onSave={onSave} isAdmin={isAdmin} />
      </ConfirmProvider>,
    );
    return onSave;
  }

  it("lets an admin correct it and sends it as plain rupees", async () => {
    const onSave = await renderEdit(true);
    const input = screen.getByLabelText("Placement CTC in rupees a year");
    expect(input.value).toBe("1200000");
    fireEvent.change(input, { target: { value: "9,00,000" } });
    fireEvent.click(screen.getByRole("button", { name: /Save changes/ }));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(onSave.mock.calls[0][0].placement_ctc).toBe("900000");
  });

  it("is not shown to, or sent by, anyone else", async () => {
    const onSave = await renderEdit(false);
    expect(screen.queryByLabelText("Placement CTC in rupees a year")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /Save changes/ }));
    await waitFor(() => expect(onSave).toHaveBeenCalledTimes(1));
    expect(JSON.stringify(onSave.mock.calls[0][0])).not.toContain("placement_ctc");
  });
});

describe("Offer detected, not Selected", () => {
  it("lists them and marks one Selected with the ordinary candidate update", async () => {
    const calls = [];
    vi.stubGlobal("fetch", vi.fn(async (url, init = {}) => {
      calls.push({ url, init });
      if (init.method === "PATCH") return { json: async () => ({ status: "ok" }) };
      return { json: async () => ({
        status: "ok", items: [], totals: { due: 0, received: 0, outstanding: 0, needs_ctc: 0, count: 0 },
        awaiting_selection: [{ candidate_id: "c9", name: "Mira Fakename", reference: "Referrer One",
          mail_status: "Offer Accepted", confidence: 0.96, detected_at: "2026-11-25" }],
        auto_select: false,
      }) };
    }));
    render(<PlacementFees onClose={() => {}} apiBase="" />);
    const row = await screen.findByTestId("awaiting-c9");
    expect(row.textContent).toContain("Offer Accepted · 96%");
    fireEvent.click(within(row).getByRole("button", { name: "Mark Selected" }));
    await waitFor(() => expect(calls.filter((c) => c.init.method === "PATCH")).toHaveLength(1));
    const patch = calls.find((c) => c.init.method === "PATCH");
    expect(patch.url).toBe("/candidates/c9");
    expect(JSON.parse(patch.init.body)).toEqual({ stage: "completed" });
  });
});
