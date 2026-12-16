/**
 * Mail Alerts as the approved mockup draws it (8 Dec 2026): four tabs in one
 * strip, search / Filters / Sort / Refresh on one row, a flat table of mails --
 * Candidate, Company, Status, Email Subject, Received (IST), Confidence,
 * Action -- and a pager of rows per page, the range and numbered pages.
 *
 * The fixture is the mockup's own screen: All Alerts open on 232 mails, the
 * other tabs at 0, 2 and 18. Run with LAYOUT_CAPTURE_DIR set to lay it out in
 * scripts/layout_harness.py.
 */
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ConfirmProvider } from "../context/ConfirmContext.jsx";
import { captureLayout } from "../test/captureLayout.js";
import { MailMonitoringNotifications, pageWindow, receivedLabel } from "./MailMonitoringNotifications.jsx";

class FakeWebSocket {
  static OPEN = 1;
  readyState = 1;
  constructor() { setTimeout(() => this.onopen?.(), 0); }
  send() {}
  close() { this.onclose?.(); }
}

const mail = (id, over) => ({
  id, candidate_id: "cand-1", candidate_name: "Asha Verma", candidate_email: "asha@example.com",
  classification: "interview_confirmed", candidate_status: "Interview Automatically Booked",
  booking_status: "Auto Booked", ai_confidence: 0.99, is_read: true, created_at: "2026-12-08T09:52:00Z", ...over,
});
const ROWS = [
  mail("m1", { company_name: "Northwind Systems", email_subject: "Interview Invitation: Northwind Systems - Data Engineer, Round 1", email_received_at: "2026-12-08T09:51:00Z" }),
  mail("m2", { company_name: "Contoso Partners", email_subject: "Fw: Greet & Meet with ASHA VERMA - Contoso Partners Hiring", email_received_at: "2026-12-07T15:42:00Z" }),
  mail("m3", { company_name: "", email_subject: "Screening call for Fabrikam", email_received_at: "2026-12-07T12:13:00Z" }),
  mail("m4", { candidate_id: "cand-2", candidate_name: "Ravi Menon", candidate_email: "ravi@example.com", company_name: "Tailspin", email_subject: "Test Call - ServiceNow AI developer - Tailspin Toys", email_received_at: "2026-11-26T09:39:00Z" }),
  mail("m5", { candidate_id: "cand-2", candidate_name: "Ravi Menon", candidate_email: "ravi@example.com", company_name: "Tailspin", email_subject: "Interview with Tailspin", email_received_at: "2026-11-25T07:09:00Z" }),
];

let calls;
function install({ rows = ROWS, total = 232 } = {}) {
  calls = [];
  vi.stubGlobal("WebSocket", FakeWebSocket);
  vi.stubGlobal("fetch", vi.fn((url, init = {}) => {
    const href = String(url);
    calls.push({ href, method: init.method || "GET" });
    const body = href.includes("/mail-monitoring/candidates") ? { status: "ok", candidates: [] }
      : href.includes("/summary") ? { summary: { unread: 0, ai_retry_pending: 2, booking_failed: 18, visible_total: total } }
        : href.includes("/notifications?") ? { notifications: rows, total, email_count: total }
          : { status: "ok" };
    return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
  }));
}
beforeEach(() => { localStorage.clear(); install(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const renderScreen = () => render(<ConfirmProvider><MailMonitoringNotifications /></ConfirmProvider>);
const listCalls = () => calls.filter((c) => c.href.includes("/mail-monitoring/notifications?"));
const posts = () => calls.filter((c) => c.method === "POST").map((c) => c.href.replace(/^.*\/notifications\//, ""));
async function openAllAlerts() {
  renderScreen();
  fireEvent.click(await screen.findByRole("tab", { name: /^All Alerts/ }));
  await waitFor(() => expect(document.querySelectorAll("tr.mail-alerts__row")).toHaveLength(5));
}

describe("the mockup's screen", () => {
  it("renders the tabs, toolbar, columns and pager it draws", async () => {
    await openAllAlerts();
    captureLayout("mail-alerts-mockup", document.querySelector(".mail-alerts"));
    expect(screen.getAllByRole("tab").map((tab) => tab.textContent)).toEqual([
      "Unread Invitations 0", "AI Retry Pending 2", "Booking Failed 18", "All Alerts 232",
    ]);
    expect(screen.getByRole("tab", { name: /^All Alerts/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByLabelText("Search notifications")).toHaveAttribute("placeholder", "Search candidate, email, company or subject");
    expect(document.querySelector(".ui-filter-disclosure__summary")).toHaveAccessibleName("Filters");
    expect(screen.getByLabelText("Sort")).toHaveValue("newest");
    expect(screen.getByRole("button", { name: "Refresh" })).toBeInTheDocument();
    expect([...document.querySelectorAll(".mail-alerts__table th")].map((th) => th.textContent)).toEqual([
      "Candidate", "Company", "Status", "Email Subject", "Received (IST)", "Confidence", "Action",
    ]);
    expect(screen.getByLabelText("Rows per page")).toHaveValue("20");
    expect(screen.getByText("1–20 of 232")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Page 1 of 12" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("button", { name: "Page 12 of 12" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Previous page" })).toBeDisabled();
  });

  it("shows one row per mail, the candidate on every row", async () => {
    await openAllAlerts();
    const [first, , third] = document.querySelectorAll("tr.mail-alerts__row");
    const cells = [...first.cells].map((td) => td.textContent);
    expect(cells).toEqual(["Asha Verma", "Northwind Systems", "Interview Automatically Booked",
      "Interview Invitation: Northwind Systems - Data Engineer, Round 1", "8 Dec 2026, 3:21 PM", "99%", ""]);
    expect(first.cells[3]).toHaveAttribute("title", "Interview Invitation: Northwind Systems - Data Engineer, Round 1");
    expect(first.querySelector(".mail-status")).toHaveClass("mail-status--success", "mail-status--interview");
    // A mail with no company says so with a dash, as the mockup does.
    expect(third.cells[1].textContent).toBe("—");
    // One action per row: open the alert.
    expect(within(first).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual(["Open alert"]);
  });

  it("pages by mail: the table asks for a flat page of 20, and Next asks for the second", async () => {
    await openAllAlerts();
    const last = new URLSearchParams(listCalls().at(-1).href.split("?")[1]);
    expect(last.get("limit")).toBe("20");
    expect(last.get("offset")).toBe("0");
    expect(last.has("group_by")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    await waitFor(() => expect(new URLSearchParams(listCalls().at(-1).href.split("?")[1]).get("offset")).toBe("20"));
    fireEvent.click(screen.getByRole("button", { name: "Page 12 of 12" }));
    await waitFor(() => expect(new URLSearchParams(listCalls().at(-1).href.split("?")[1]).get("offset")).toBe("220"));
    expect(await screen.findByText("221–232 of 232")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next page" })).toBeDisabled();
  });

  it("changes rows per page and sort through the same request", async () => {
    await openAllAlerts();
    fireEvent.change(screen.getByLabelText("Rows per page"), { target: { value: "50" } });
    await waitFor(() => expect(new URLSearchParams(listCalls().at(-1).href.split("?")[1]).get("limit")).toBe("50"));
    fireEvent.change(screen.getByLabelText("Sort"), { target: { value: "oldest" } });
    await waitFor(() => expect(new URLSearchParams(listCalls().at(-1).href.split("?")[1]).get("sort")).toBe("oldest"));
  });

  it("keeps mark read / unread and dismiss, in the alert", async () => {
    await openAllAlerts();
    fireEvent.click(within(document.querySelector("tr.mail-alerts__row")).getByRole("button", { name: "Open alert" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Automation")).toBeInTheDocument();
    expect(within(dialog).getByText("Auto Booked")).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole("button", { name: "Mark as unread" }));
    await waitFor(() => expect(posts()).toContain("m1/unread"));
    fireEvent.click(await within(dialog).findByRole("button", { name: "Mark as read" }));
    await waitFor(() => expect(posts()).toContain("m1/read"));
    fireEvent.click(within(dialog).getByRole("button", { name: "Dismiss alert" }));
    await waitFor(() => expect(posts()).toContain("m1/dismiss"));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("keeps downloads, Clear all and the alarm sound in the Filter panel", async () => {
    await openAllAlerts();
    const panel = document.querySelector(".ui-filter-disclosure__fields");
    expect(within(panel).getByRole("button", { name: "Download 232 Mails" })).toBeEnabled();
    expect(within(panel).getByRole("button", { name: "Download as JSON" })).toBeEnabled();
    expect(within(panel).getByRole("button", { name: "Clear all notifications" })).toBeEnabled();
    expect(within(panel).getByRole("group", { name: "Selection alarm sound" })).toBeInTheDocument();
    for (const name of ["Candidate filter", "Alert type filter", "Booking result filter"]) {
      expect(within(panel).getByLabelText(name)).toBeInTheDocument();
    }
    // None of it is on the page until Filter opens.
    const details = document.querySelector(".mail-alerts__toolbar details.ui-filter-disclosure");
    expect(details).not.toHaveAttribute("open");
    details.open = true;
    captureLayout("mail-alerts-filter-open", document.querySelector(".mail-alerts"));
  });

  it("counts only the panel's own filters on the Filter button", async () => {
    await openAllAlerts();
    expect(document.querySelector(".ui-filter-disclosure__summary")).toHaveAccessibleName("Filters");
    fireEvent.change(screen.getByLabelText("Booking result filter"), { target: { value: "blocked" } });
    expect(document.querySelector(".ui-filter-disclosure__summary")).toHaveAccessibleName("Filters, 1 in use");
    expect(document.querySelector(".ui-filter-disclosure__summary .ui-filter-button__badge").textContent).toBe("(1)");
  });
});

describe("helpers", () => {
  it("writes the received time on one line, in IST", () => {
    expect(receivedLabel("2026-12-08T09:51:00Z")).toBe("8 Dec 2026, 3:21 PM");
    expect(receivedLabel(null)).toBe("—");
  });

  it("numbers the pages around the current one", () => {
    expect(pageWindow(0, 1)).toEqual([1]);
    expect(pageWindow(0, 3)).toEqual([1, 2, 3]);
    expect(pageWindow(0, 12)).toEqual([1, 2, 3, "gap-12", 12]);
    expect(pageWindow(5, 12)).toEqual([1, "gap-5", 5, 6, 7, "gap-12", 12]);
    expect(pageWindow(2, 12)).toEqual([1, 2, 3, 4, "gap-12", 12]);
    expect(pageWindow(11, 12)).toEqual([1, "gap-10", 10, 11, 12]);
  });
});
