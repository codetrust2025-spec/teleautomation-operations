/**
 * Team management labels a member who has left; Earnings keeps their row.
 *
 * The server adds team_status / team_inactive_from to each performer without
 * changing a figure (tests/test_team_management.py). Here: the row is still
 * rendered with its balance, and reads "Former".
 */
import React from "react";
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import EarningsBreakdown from "./EarningsBreakdown.jsx";

const ACTIVE = { name: "Alpha Member", count: 4, completed: 1, revenue_total: 40000, commission_total: 10000,
  auto_earnings_total: 10000, salary_total: 0, paid_out_total: 10000, net_payable: 0, team_status: "active", team_inactive_from: null };
const FORMER = { name: "Beta Member", count: 0, completed: 0, revenue_total: 0, commission_total: 0,
  auto_earnings_total: 40000, salary_total: 40000, paid_out_total: 0, net_payable: 80000, prior_balance: 40000,
  team_status: "former", team_inactive_from: "2026-10" };

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Earnings and former team members", () => {
  it("keeps a former member's row and balance, labelled Former", () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({ status: "ok", candidates: [] }) })));
    render(<EarningsBreakdown stats={{ top_performers: [ACTIVE, FORMER] }} month="2026-12" onClose={() => {}} />);
    const formerRow = screen.getByText("Beta Member").closest("tr");
    expect(within(formerRow).getByText("Former · from 2026-10")).toBeInTheDocument();
    expect(formerRow.textContent).toMatch(/80,000/);
    const activeRow = screen.getByText("Alpha Member").closest("tr");
    expect(within(activeRow).queryByText(/Former/)).not.toBeInTheDocument();
  });
});
