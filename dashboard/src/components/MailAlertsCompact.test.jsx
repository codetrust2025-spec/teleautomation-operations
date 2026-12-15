/**
 * Mail Alerts: the table's content and its states (20 Oct; flat since 8 Dec
 * 2026, when the approved mockup replaced the grouped table).
 *
 * Asserted here: the labels are evened out without changing what they say;
 * every alert of the page renders as its own row, its long values carrying
 * their whole text as a tooltip; the one row action is named and reachable; an
 * empty result says why and offers the way back; and the layout rules (jsdom
 * performs no layout, so the stylesheet is read) keep the table in its panel
 * without a sideways scroll. MailAlertsMockup.test.jsx covers the screen the
 * mockup draws.
 */
import React from "react";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ConfirmProvider } from "../context/ConfirmContext.jsx";
import { captureLayout } from "../test/captureLayout.js";
import { MailMonitoringNotifications, automationLabel, automationTone, displayLabel } from "./MailMonitoringNotifications.jsx";

const HERE = dirname(fileURLToPath(import.meta.url));
const CSS = readFileSync(join(HERE, "..", "recruitmentMail.css"), "utf-8").replace(/\r\n/g, "\n");

class FakeWebSocket {
  static OPEN = 1;
  readyState = 1;
  constructor() { setTimeout(() => this.onopen?.(), 0); }
  send() {}
  close() { this.onclose?.(); }
}

// Invented candidates, shaped like production on 20 Oct: every booking outcome
// it holds, the one lower-case status, and alerts with no booking at all.
const LONG_SUBJECT = "Invitation: Technical Interview Round 2 for the Senior Data Engineer role at Example Analytics Private Limited (Hyderabad) - please confirm your availability";
const alert = (id, over = {}) => ({
  id, candidate_id: `cand-${id}`, candidate_name: `Candidate ${id}`, candidate_email: `candidate${id}@example.com`,
  company_name: "Example Analytics", job_role: "Data Engineer", classification: "interview_confirmed",
  candidate_status: "Interview Automatically Booked", booking_status: "Auto Booked",
  email_subject: `Interview invitation ${id}`, ai_confidence: 0.92,
  email_received_at: "2026-10-19T09:30:00Z", created_at: "2026-10-19T09:31:00Z", is_read: false, ...over,
});
const ROWS = [
  alert("a1", { email_subject: LONG_SUBJECT }),
  alert("a2", { candidate_status: "Interview Rescheduled", booking_status: "Rescheduled", is_read: true }),
  alert("a3", { candidate_status: "Interview Cancelled", booking_status: "Cancelled", classification: "interview_cancelled" }),
  alert("a4", { candidate_status: "Booking Removed", booking_status: "Booking Removed" }),
  alert("a5", { candidate_status: "Automatic Booking Blocked", booking_status: "Blocked" }),
  alert("a6", { candidate_status: "Needs reading", booking_status: null, classification: "interview_needs_reading" }),
  alert("a7", { candidate_status: "Offer Received", booking_status: null, classification: "offer_received" }),
  ...Array.from({ length: 13 }, (_, i) => alert(`b${i + 1}`, { candidate_status: "Interview Shortlisted", booking_status: null, classification: "interview_shortlisted" })),
];

let calls;
let listed;
function install(rows = ROWS, total = 184) {
  calls = [];
  listed = rows;
  vi.stubGlobal("WebSocket", FakeWebSocket);
  vi.stubGlobal("fetch", vi.fn((url, init = {}) => {
    const href = String(url);
    calls.push({ href, method: init.method || "GET" });
    const body = href.includes("/mail-monitoring/candidates") ? { status: "ok", candidates: [] }
      : href.includes("/summary") ? { summary: { unread: 6, ai_retry_pending: 17, visible_total: total } }
        : href.includes("/notifications?") ? { notifications: listed, total, email_count: total }
          : { status: "ok" };
    return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
  }));
}
beforeEach(() => install());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const renderScreen = () => render(<ConfirmProvider><MailMonitoringNotifications /></ConfirmProvider>);
const rows = () => [...document.querySelectorAll("tr.mail-alerts__row")];
const rowOf = (id) => rows().find((tr) => tr.cells[0].textContent === `Candidate ${id}`);
// The table's own request; with a filter set each tab is also counted with limit=1.
const lastList = () => calls.filter((c) => c.href.includes("/mail-monitoring/notifications?") && !c.href.includes("limit=1&")).at(-1)?.href || "";
const posts = () => calls.filter((c) => c.method === "POST").map((c) => c.href.replace(/^.*\/notifications\//, ""));

describe("labels", () => {
  it("even out the case without changing what they say", () => {
    expect(displayLabel("Needs reading")).toBe("Needs Reading");
    expect(displayLabel("AUTOMATED")).toBe("Automated");
    expect(displayLabel("auto_booked")).toBe("Auto Booked");
    expect(displayLabel("BGV")).toBe("BGV");
    expect(displayLabel("HR confirmation")).toBe("HR Confirmation");
    expect(displayLabel("Interview Automatically Booked")).toBe("Interview Automatically Booked");
    expect(displayLabel("Offer of employment")).toBe("Offer of Employment");
  });

  it("call an alert that changed no booking Automated, in the tone of every other outcome", () => {
    expect(automationLabel({ booking_status: null })).toBe("Automated");
    expect(automationLabel({ automation_state: "AUTOMATED" })).toBe("Automated");
    expect([
      ["Auto Booked", "success"], ["Rescheduled", "info"], ["Booking Removed", "warning"],
      ["Blocked", "warning"], ["Cancelled", "danger"], [null, "neutral"],
    ].map(([booking_status]) => automationTone({ booking_status }))).toEqual(["success", "info", "warning", "warning", "danger", "neutral"]);
  });
});

describe("the alerts table", () => {
  it("shows every alert of the page, with the range and the pages", async () => {
    renderScreen();
    await waitFor(() => expect(rows()).toHaveLength(20));
    // The page unit is the mail.
    expect(screen.getByText("1–20 of 184")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next page" })).toBeEnabled();
  });

  it("shows each status as an evened-out badge in its tone", async () => {
    renderScreen();
    await waitFor(() => expect(rows()).toHaveLength(20));
    const badge = (id) => rowOf(id).querySelector(".mail-status");
    expect(badge("a6").textContent).toBe("Needs Reading");
    expect(badge("a1")).toHaveClass("mail-status--success");
    expect(badge("a2")).toHaveClass("mail-status--info");
    expect(badge("a3")).toHaveClass("mail-status--danger");
    expect(badge("a4")).toHaveClass("mail-status--warning");
    expect(badge("a7")).toHaveClass("mail-status--selection");
    expect(document.querySelector(".mail-alerts__table").textContent).not.toContain("AUTOMATED");
  });

  it("gives every long value its whole text as a tooltip", async () => {
    renderScreen();
    await waitFor(() => expect(rows()).toHaveLength(20));
    const a1 = rowOf("a1");
    expect(a1.querySelector(".mail-alerts__cell--subject")).toHaveAttribute("title", LONG_SUBJECT);
    expect(a1.querySelector(".mail-alerts__cell--candidate")).toHaveAttribute("title", "candidatea1@example.com");
    expect(a1.querySelector(".mail-alerts__cell--company")).toHaveAttribute("title", "Example Analytics · Data Engineer");
    expect(a1.querySelector(".mail-status")).toHaveAttribute("title", "Interview Automatically Booked");
    expect(a1.querySelector(".mail-alerts__cell--received").getAttribute("title")).toMatch(/19 Oct 2026/);
  });

  it("says why a blocked booking was blocked, in the row", async () => {
    install([alert("x1", { booking_block_reason_code: "slot_taken" })], 1);
    renderScreen();
    await waitFor(() => expect(rows()).toHaveLength(1));
    expect(rows()[0].querySelector(".mail-status__reason").textContent).toBe("Reason: We couldn't finish this automatically.");
  });

  it("names its one action, as a button with a tooltip, and opens the row from the keyboard", async () => {
    renderScreen();
    await waitFor(() => expect(rows()).toHaveLength(20));
    for (const tr of rows()) {
      const actions = [...tr.querySelectorAll("button")];
      expect(actions.map((b) => b.getAttribute("aria-label"))).toEqual(["Open alert"]);
      expect(actions[0]).toHaveAttribute("type", "button");
      expect(actions[0]).toHaveAttribute("title", "Open alert");
      expect(tr).toHaveAttribute("tabindex", "0");
    }
    fireEvent.keyDown(rowOf("a7"), { key: "Enter" });
    expect(await screen.findByRole("dialog", { name: "Mail monitoring notification" })).toBeInTheDocument();
  });

  it("opens the alert from its Open action without the row opening it a second time", async () => {
    renderScreen();
    await waitFor(() => expect(rows()).toHaveLength(20));
    fireEvent.click(within(rowOf("a7")).getByRole("button", { name: "Open alert" }));
    const dialog = await screen.findByRole("dialog", { name: "Mail monitoring notification" });
    expect(within(dialog).getByRole("heading", { name: "Offer Received" })).toBeInTheDocument();
    await waitFor(() => expect(posts()).toEqual(["a7/read"]));
  });
});

describe("the controls", () => {
  it("puts the tabs above Search, Filter, Sort and Refresh, with no connection chip of its own", async () => {
    renderScreen();
    await waitFor(() => expect(rows()).toHaveLength(20));
    const tabs = document.querySelector(".mail-alerts__tabbar");
    expect(within(tabs).getAllByRole("tab").map((t) => t.textContent)).toEqual(["Unread Invitations 6", "AI Retry Pending 17", "Booking Failed 0", "All Alerts 184"]);
    const toolbar = document.querySelector(".mail-alerts__toolbar");
    expect(tabs.compareDocumentPosition(toolbar) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    for (const name of ["Search notifications", "Candidate filter", "Alert type filter", "Booking result filter", "Sort"]) {
      expect(within(toolbar).getByLabelText(name)).toBeInTheDocument();
    }
    expect(within(toolbar).getByRole("button", { name: "Refresh" })).toBeInTheDocument();
    // The shell header already says whether mail updates are live.
    expect(screen.queryByRole("status", { name: "Mail connection" })).toBeNull();
    captureLayout("mail-alerts", document.querySelector(".mail-alerts"));
  });
});

describe("an empty result", () => {
  it("says no alert matches and clears the filters in one step", async () => {
    renderScreen();
    await waitFor(() => expect(rows()).toHaveLength(20));
    listed = [];
    fireEvent.change(screen.getByLabelText("Search notifications"), { target: { value: "nobody" } });
    // The filter hides the 6 unread alerts the badge counted before it was set.
    await screen.findByText("None of the 6 in Unread Invitations match these filters.");
    expect(lastList()).toContain("search=nobody");
    expect(screen.getByText("Try another search, or reset the filters.")).toBeInTheDocument();
    captureLayout("mail-alerts-empty", document.querySelector(".mail-alerts"));
    listed = ROWS;
    // The empty state offers the same shared Reset Filters as the filter row.
    expect(screen.getAllByRole("button", { name: "Reset Filters" })).toHaveLength(2);
    fireEvent.click(document.querySelector(".mail-empty-state .ui-reset-filters"));
    await waitFor(() => expect(rows()).toHaveLength(20));
    expect(lastList()).not.toContain("search=");
    expect(screen.getByLabelText("Search notifications")).toHaveValue("");
  });

  it("offers no reset in the empty state when the tab alone is empty, and the filter row's is off", async () => {
    install([], 0);
    renderScreen();
    await screen.findByText("No unread invitations. All caught up!");
    expect(screen.getByText("New invitations appear here as soon as they arrive.")).toBeInTheDocument();
    expect(document.querySelector(".mail-empty-state .ui-reset-filters")).toBeNull();
    expect(screen.getByRole("button", { name: "Reset Filters" })).toBeDisabled();
    expect(document.querySelectorAll("tbody tr")).toHaveLength(1);
    expect(document.querySelector(".mail-alerts__pager")).toBeNull();
  });
});

describe("the Selection Related and Interview Related pages", () => {
  const renderCategory = (category) => render(<ConfirmProvider><MailMonitoringNotifications category={category} /></ConfirmProvider>);

  it.each(["selection", "interview"])("%s lays out its rows, controls and filters", async (category) => {
    renderCategory(category);
    await waitFor(() => expect(rows()).toHaveLength(20));
    captureLayout(`mail-alerts-${category}`, document.querySelector(".mail-alerts"));
  });

  it("says what Selection holds when it is empty, not invitations", async () => {
    install([], 0);
    renderCategory("selection");
    await screen.findByText("No selection alerts yet.");
    fireEvent.click(screen.getByRole("tab", { name: /^Unread/ }));
    await screen.findByText("No unread selection alerts. All caught up!");
    expect(screen.getByText("New selections, offers, joining and final HR confirmations appear here as soon as they arrive.")).toBeInTheDocument();
    expect(screen.queryByText(/invitations/i)).toBeNull();
    captureLayout("mail-alerts-selection-empty", document.querySelector(".mail-alerts"));
  });

  it("says what Interview holds when it is empty", async () => {
    install([], 0);
    renderCategory("interview");
    await screen.findByText("No interview alerts yet.");
    fireEvent.click(screen.getByRole("tab", { name: /^Unread/ }));
    await screen.findByText("No unread interview alerts. All caught up!");
    expect(screen.getByText("New interview invitations, shortlists and schedule changes appear here as soon as they arrive.")).toBeInTheDocument();
  });
});

describe("a time in the table", () => {
  it("reads as a dash when there is none", async () => {
    install([alert("x1", { email_received_at: null })], 1);
    renderScreen();
    await waitFor(() => expect(rows()).toHaveLength(1));
    expect(rows()[0].querySelector(".mail-alerts__cell--received").textContent).toBe("—");
    captureLayout("mail-alerts-few", document.querySelector(".mail-alerts"));
  });
});

describe("the layout rules", () => {
  const block = CSS.slice(CSS.indexOf("/* ── Mail Alerts (8 Dec 2026, the approved mockup)"));
  const rule = (selector) => {
    const at = block.indexOf(`${selector} {`);
    expect(at, `${selector} has no rule`).toBeGreaterThan(-1);
    return block.slice(at, block.indexOf("}", at));
  };

  it("never give the table a minimum width that scrolls it sideways", () => {
    expect(block).not.toMatch(/\.mail-alerts__table[^{]*\{[^}]*min-width:\s*\d{3,}px/);
    expect(rule(".mail-alerts__table")).toMatch(/table-layout: fixed;/);
  });

  it("scroll a long list inside the panel, under a header that stays", () => {
    expect(rule(".mail-alerts__table-wrap")).toMatch(/overflow: auto;/);
    expect(rule(".mail-alerts__table th")).toMatch(/position: sticky;/);
  });

  it("cut a long value to one line with an ellipsis; the tooltip has the rest", () => {
    const cell = rule(".mail-alerts__cell");
    expect(cell).toMatch(/text-overflow: ellipsis;/);
    expect(cell).toMatch(/white-space: nowrap;/);
  });

  it("turn each alert into a card on a narrow screen, with a 44px Open", () => {
    const narrow = block.slice(block.indexOf("@media (max-width: 1180px) {"));
    expect(narrow).toMatch(/\.mail-alerts__table thead \{ display: none; \}/);
    expect(narrow).toMatch(/\.mail-alerts__row \{[^}]*display: grid;/);
    expect(narrow).toMatch(/\.mail-alerts__open \{ width: 44px; height: 44px; \}/);
  });
});
