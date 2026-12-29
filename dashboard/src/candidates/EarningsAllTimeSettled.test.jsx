import React from "react";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import EarningsBreakdown from "./EarningsBreakdown.jsx";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const fmt = (v) => `₹${Number(v).toLocaleString("en-IN")}`;

// Synthetic former member, all-time: commission and the one paid salary month
// are fully paid out once April (settled before the ledger) is set aside.
const FORMER = {
  name: "Sam Former",
  count: 3,
  completed: 3,
  revenue_total: 75000,
  commission_total: 37500,
  salary_total: 40000,
  auto_earnings_total: 77500,
  paid_out_total: 67500,
  recoveries_total: 0,
  prior_balance: 0,
  settled_before_ledger: 10000,
  net_payable: 0,
  carry_forward_receivable: 0,
};

function renderAllTime(performers) {
  vi.stubGlobal(
    "fetch",
    vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({ status: "ok", candidates: [] }) })),
  );
  return render(
    <EarningsBreakdown
      stats={{ top_performers: performers }}
      month="all"
      monthOptions={[{ value: "all", label: "All time" }]}
      formatCurrency={fmt}
      apiBase="/api"
    />,
  );
}

function line(ledger, label) {
  return within(ledger).getByText(label).closest(".earn-ledger-row").querySelector(".earn-ledger-value").textContent;
}

const toNumber = (text) => {
  const digits = Number(String(text).replace(/[^0-9]/g, "")) || 0;
  return /^[−-]/.test(text) ? -digits : digits;
};

describe("all-time balance of a settled former member", () => {
  it("shows the settled April–May line so the sum reaches the ledger's zero, not a recovery", async () => {
    renderAllTime([FORMER]);
    const row = screen.getAllByText("Sam Former").find((el) => el.closest("tr.earn-row")).closest("tr");
    expect(within(row).getByText("Settled")).toBeInTheDocument();
    expect(row.textContent).toContain("Settled Apr–May 2026, before the ledger: −₹10,000");
    expect(row.textContent).not.toMatch(/Overpaid|recover/i);

    fireEvent.click(row);
    const ledger = await waitFor(() => {
      const el = document.querySelector(".earn-ledger");
      expect(el).toBeInTheDocument();
      return el;
    });
    const settled = line(ledger, "Settled Apr–May 2026, before the ledger");
    expect(settled).toBe("−₹10,000");
    const total =
      toNumber(line(ledger, "Opening balance")) +
      toNumber(line(ledger, "Referral earnings")) +
      toNumber(line(ledger, "Salary")) +
      toNumber(line(ledger, "Paid out")) +
      toNumber(settled);
    expect(total).toBe(toNumber(line(ledger, /^Closing balance/)));
    expect(total).toBe(0);
  });

  it("adds no settled line when there is nothing settled before the ledger", () => {
    renderAllTime([{ ...FORMER, settled_before_ledger: 0, paid_out_total: 77500 }]);
    expect(screen.queryByText(/before the ledger/)).not.toBeInTheDocument();
  });
});
