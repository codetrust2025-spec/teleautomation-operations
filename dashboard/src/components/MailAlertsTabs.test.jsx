/**
 * Mail Alerts: compact tab strip
 *
 * Three tabs sit above the filter row:
 *   1. Unread Invitations  — selected by default, requests is_read=false
 *   2. AI Retry Pending    — requests priority=retry_pending
 *   3. All Alerts          — no extra filter
 *
 * Switching tabs immediately changes the server request; page resets to 0.
 * Live counts on each tab come from the summary endpoint and update when
 * alerts are read or dismissed.
 * The existing candidate / alert-type / search / booking-result filters
 * remain active inside any tab (they combine with the tab's own filter).
 */

import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MailMonitoringNotifications, MAIL_TABS } from "./MailMonitoringNotifications.jsx";
import { ConfirmProvider } from "../context/ConfirmContext.jsx";

class FakeWebSocket {
  static OPEN = 1;
  readyState = 1;
  constructor() { setTimeout(() => this.onopen?.(), 0); }
  send() {}
  close() { this.onclose?.(); }
}

const SUMMARY = { visible_total: 109, ai_retry_pending: 17, unread: 34, selection_related: 12, interview_related: 88 };

function response(body) {
  return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
}

let listRequests = [];
let summaryRequests = [];

function install(summaryOverride = {}, tabCounts = null) {
  listRequests = [];
  summaryRequests = [];
  vi.stubGlobal("WebSocket", FakeWebSocket);
  vi.stubGlobal("fetch", vi.fn((url) => {
    const path = String(url);
    if (path.includes("/notifications?")) {
      const params = new URL(path, "http://test.invalid").searchParams;
      listRequests.push(params);
      return response({ notifications: [], total: 0, tab_counts: params.has("include_tab_counts") ? tabCounts : null });
    }
    if (path.includes("/summary")) {
      summaryRequests.push(path);
      return response({ summary: { ...SUMMARY, ...summaryOverride } });
    }
    if (path.includes("/candidates")) return response({ candidates: [] });
    return response({ status: "ok" });
  }));
}

// The table's own request; with a filter set each tab is also counted with limit=1.
const lastList = () => listRequests.filter((p) => p.get("limit") !== "1").at(-1);
const renderScreen = () => render(<ConfirmProvider><MailMonitoringNotifications /></ConfirmProvider>);

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

// ── Tab definition ────────────────────────────────────────────────────────────

describe("MAIL_TABS definition", () => {
  it("exports exactly four tabs in the required order", () => {
    // Selection Related and Interview Related are submenu pages, not tabs.
    expect(MAIL_TABS.map((t) => t.id)).toEqual(["unread", "retry", "booking", "all"]);
    expect(MAIL_TABS.map((t) => t.label)).toEqual([
      "Unread Invitations",
      "AI Retry Pending",
      "Booking Failed",
      "All Alerts",
    ]);
  });

  it("files booking failures apart from AI retries", () => {
    expect(MAIL_TABS.find((t) => t.id === "retry").filterValue).toBe("retry_pending");
    expect(MAIL_TABS.find((t) => t.id === "booking").filterValue).toBe("booking_failed");
  });
});

it("uses the counts from the filtered list without sending requests for each tab", async () => {
  install({}, { unread: 2, retry: 3, booking: 4, all: 5 });
  renderScreen();
  await waitFor(() => expect(lastList()).toBeDefined());
  fireEvent.change(screen.getByLabelText("Search notifications"), { target: { value: "example" } });
  await waitFor(() => expect(screen.getByRole("tab", { name: /All Alerts/ })).toHaveTextContent("All Alerts5"));
  expect(lastList().get("search")).toBe("example");
  expect(lastList().get("include_tab_counts")).toBe("true");
  expect(listRequests.filter(params => params.get("limit") === "1")).toHaveLength(0);
});

// ── Default state ─────────────────────────────────────────────────────────────

describe("default tab", () => {
  beforeEach(() => install());

  it("renders a tablist with four tabs", async () => {
    renderScreen();
    const nav = await screen.findByRole("tablist", { name: "Mail alerts filter tabs" });
    const tabs = [...nav.querySelectorAll("[role='tab']")];
    expect(tabs).toHaveLength(4);
    expect(tabs.map((t) => t.textContent.replace(/\d+\+?/g, "").trim())).toEqual([
      "Unread Invitations",
      "AI Retry Pending",
      "Booking Failed",
      "All Alerts",
    ]);
  });

  it("selects Unread Invitations by default", async () => {
    renderScreen();
    const tab = await screen.findByRole("tab", { name: /Unread Invitations/ });
    expect(tab).toHaveAttribute("aria-selected", "true");
  });

  it("sends is_read=false on the initial request", async () => {
    renderScreen();
    await waitFor(() => expect(listRequests.length).toBeGreaterThan(0));
    expect(lastList().get("is_read")).toBe("false");
    expect(lastList().has("priority")).toBe(false);
  });
});

// ── Count badges ──────────────────────────────────────────────────────────────

describe("live count badges", () => {
  beforeEach(() => install());

  it("shows unread count on Unread Invitations tab", async () => {
    renderScreen();
    await waitFor(() => expect(summaryRequests.length).toBeGreaterThan(0));
    const tab = await screen.findByRole("tab", { name: /Unread Invitations/ });
    expect(tab.textContent).toContain(String(SUMMARY.unread));
  });

  it("shows ai_retry_pending count on AI Retry Pending tab", async () => {
    renderScreen();
    await waitFor(() => expect(summaryRequests.length).toBeGreaterThan(0));
    const tab = await screen.findByRole("tab", { name: /AI Retry Pending/ });
    expect(tab.textContent).toContain(String(SUMMARY.ai_retry_pending));
  });

  it("shows visible_total count on All Alerts tab", async () => {
    renderScreen();
    await waitFor(() => expect(summaryRequests.length).toBeGreaterThan(0));
    const tab = await screen.findByRole("tab", { name: /All Alerts/ });
    // The whole count, as the mockup draws "All Alerts 232".
    expect(tab.textContent).toContain("109");
  });
});

// ── Selection Related and Interview Related pages ─────────────────────────────

const renderCategory = (category) => render(<ConfirmProvider><MailMonitoringNotifications category={category} /></ConfirmProvider>);

describe("Selection Related and Interview Related pages", () => {
  beforeEach(() => install());

  it.each(["selection", "interview"])("%s: every request, tab and count carries only that category", async (category) => {
    renderCategory(category);
    await waitFor(() => expect(listRequests.length).toBeGreaterThan(3));
    expect(listRequests.every((p) => p.get("classification_group") === category)).toBe(true);
    const nav = await screen.findByRole("tablist", { name: `${category === "selection" ? "Selection" : "Interview"} Related tabs` });
    expect([...nav.querySelectorAll("[role='tab']")].map((t) => t.textContent.replace(/\d+\+?/g, "").trim()))
      .toEqual(["Unread", "AI Retry Pending", "Booking Failed", "All Alerts"]);
    // Each tab is counted with its own category request (limit=1), not the shared summary.
    const counted = listRequests.filter((p) => p.get("limit") === "1");
    expect(counted.some((p) => p.get("is_read") === "false")).toBe(true);
    expect(counted.some((p) => p.get("priority") === "retry_pending")).toBe(true);
  });

  it.each(["selection", "interview"])("%s opens on All Alerts, so read alerts show without a click", async (category) => {
    renderCategory(category);
    const all = await screen.findByRole("tab", { name: /All Alerts/ });
    expect(all).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(lastList().get("classification_group")).toBe(category));
    expect(lastList().has("is_read")).toBe(false);
    expect(lastList().has("priority")).toBe(false);
  });

  it("switching tabs keeps the category", async () => {
    renderCategory("interview");
    await waitFor(() => expect(listRequests.length).toBeGreaterThan(0));
    fireEvent.click(await screen.findByRole("tab", { name: /^Unread/ }));
    await waitFor(() => {
      expect(lastList().get("classification_group")).toBe("interview");
      expect(lastList().get("is_read")).toBe("false");
    });
  });

  it("has search, candidate and booking filters but no alert type filter or Clear all", async () => {
    renderCategory("selection");
    await screen.findByRole("tablist", { name: "Selection Related tabs" });
    expect(screen.queryByLabelText("Alert type filter")).toBeNull();
    expect(screen.queryByRole("button", { name: "Clear all notifications" })).toBeNull();
    fireEvent.change(screen.getByLabelText("Search notifications"), { target: { value: "Infosys" } });
    await waitFor(() => {
      expect(lastList().get("search")).toBe("Infosys");
      expect(lastList().get("classification_group")).toBe("selection");
    });
  });

  it("each page carries its own alert sound controls", async () => {
    renderCategory("selection");
    expect(await screen.findByRole("group", { name: "Selection alarm sound" })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Interview alert sound" })).toBeNull();
    cleanup();
    renderCategory("interview");
    expect(await screen.findByRole("group", { name: "Interview alert sound" })).toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Selection alarm sound" })).toBeNull();
  });

  it("the main page keeps its tabs, alert type filter and Clear all", async () => {
    renderScreen();
    await screen.findByRole("tablist", { name: "Mail alerts filter tabs" });
    expect(screen.getByLabelText("Alert type filter")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Clear all notifications" })).toBeInTheDocument();
  });
});

// ── Tab switching ─────────────────────────────────────────────────────────────

describe("switching tabs", () => {
  beforeEach(() => install());

  it("selecting AI Retry Pending sends priority=retry_pending without is_read", async () => {
    renderScreen();
    await waitFor(() => expect(listRequests.length).toBeGreaterThan(0));
    fireEvent.click(await screen.findByRole("tab", { name: /AI Retry Pending/ }));
    await waitFor(() => {
      const last = lastList();
      expect(last.get("priority")).toBe("retry_pending");
      expect(last.has("is_read")).toBe(false);
    });
  });

  it("selecting All Alerts sends neither is_read nor priority", async () => {
    renderScreen();
    await waitFor(() => expect(listRequests.length).toBeGreaterThan(0));
    fireEvent.click(await screen.findByRole("tab", { name: /All Alerts/ }));
    await waitFor(() => {
      const last = lastList();
      expect(last.has("is_read")).toBe(false);
      expect(last.has("priority")).toBe(false);
    });
  });

  it("switching back to Unread Invitations restores is_read=false", async () => {
    renderScreen();
    await waitFor(() => expect(listRequests.length).toBeGreaterThan(0));
    fireEvent.click(await screen.findByRole("tab", { name: /All Alerts/ }));
    fireEvent.click(await screen.findByRole("tab", { name: /Unread Invitations/ }));
    await waitFor(() => expect(lastList().get("is_read")).toBe("false"));
  });

  it("marks the newly clicked tab as aria-selected and deselects the others", async () => {
    renderScreen();
    const retryTab = await screen.findByRole("tab", { name: /AI Retry Pending/ });
    fireEvent.click(retryTab);
    await waitFor(() => expect(retryTab).toHaveAttribute("aria-selected", "true"));
    const unreadTab = screen.getByRole("tab", { name: /Unread Invitations/ });
    const allTab = screen.getByRole("tab", { name: /All Alerts/ });
    expect(unreadTab).toHaveAttribute("aria-selected", "false");
    expect(allTab).toHaveAttribute("aria-selected", "false");
  });

  it("resets to page 0 when switching tabs", async () => {
    renderScreen();
    await waitFor(() => expect(listRequests.length).toBeGreaterThan(0));
    fireEvent.click(await screen.findByRole("tab", { name: /All Alerts/ }));
    await waitFor(() => expect(lastList().get("offset")).toBe("0"));
  });
});

// ── Filter composition ────────────────────────────────────────────────────────

describe("tab + advanced filter composition", () => {
  beforeEach(() => install());

  it("combines Unread Invitations tab with the search field", async () => {
    renderScreen();
    await waitFor(() => expect(listRequests.length).toBeGreaterThan(0));
    // Tab is already on Unread by default
    fireEvent.change(screen.getByLabelText("Search notifications"), { target: { value: "Infosys" } });
    await waitFor(() => {
      const last = lastList();
      expect(last.get("is_read")).toBe("false");
      expect(last.get("search")).toBe("Infosys");
    });
  });

  it("combines AI Retry Pending tab with alert-type filter", async () => {
    renderScreen();
    await waitFor(() => expect(listRequests.length).toBeGreaterThan(0));
    fireEvent.click(await screen.findByRole("tab", { name: /AI Retry Pending/ }));
    fireEvent.change(screen.getByLabelText("Alert type filter"), { target: { value: "interview" } });
    await waitFor(() => {
      const last = lastList();
      expect(last.get("priority")).toBe("retry_pending");
      expect(last.get("classification_group")).toBe("interview");
    });
  });

  it("tab-owned keys do not leak into each other when switching", async () => {
    renderScreen();
    await waitFor(() => expect(listRequests.length).toBeGreaterThan(0));
    // Switch to retry (sets priority=retry_pending)
    fireEvent.click(await screen.findByRole("tab", { name: /AI Retry Pending/ }));
    await waitFor(() => expect(lastList().get("priority")).toBe("retry_pending"));
    // Switch to Unread — priority must vanish, is_read must appear
    fireEvent.click(await screen.findByRole("tab", { name: /Unread Invitations/ }));
    await waitFor(() => {
      const last = lastList();
      expect(last.get("is_read")).toBe("false");
      expect(last.has("priority")).toBe(false);
    });
  });
});

// ── Empty state messages ──────────────────────────────────────────────────────

describe("tab-aware empty state", () => {
  function installEmpty() {
    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.stubGlobal("fetch", vi.fn((url) => {
      const path = String(url);
      if (path.includes("/notifications?")) return response({ notifications: [], total: 0 });
      if (path.includes("/summary")) return response({ summary: { visible_total: 0, ai_retry_pending: 0, unread: 0 } });
      if (path.includes("/candidates")) return response({ candidates: [] });
      return response({ status: "ok" });
    }));
  }

  beforeEach(() => installEmpty());

  it("shows a friendly message when Unread Invitations is empty", async () => {
    renderScreen();
    await screen.findByText("No unread invitations. All caught up!");
  });

  it("shows an appropriate message when AI Retry Pending is empty", async () => {
    renderScreen();
    fireEvent.click(await screen.findByRole("tab", { name: /AI Retry Pending/ }));
    await screen.findByText("No alerts are waiting for AI retry.");
  });

  it("shows the generic message when All Alerts is empty", async () => {
    renderScreen();
    fireEvent.click(await screen.findByRole("tab", { name: /All Alerts/ }));
    await screen.findByText("No notifications match these filters.");
  });
});

// ── Filters carried across tabs ───────────────────────────────────────────────
//
// Production, 5 Nov 2026: Unread Invitations said 7 above an empty table. The
// badges counted every alert while the table also applied the alert-type,
// search, candidate and booking filters, which stay set across tabs -- all 7
// unread alerts were interview alerts, and "Selection Related" was picked.

describe("badges follow the filters the table applies", () => {
  const UNREAD_ROWS = Array.from({ length: 7 }, (_, index) => ({
    id: `n${index}`, classification: "interview_shortlisted", candidate_id: "c1",
    candidate_name: "Test Candidate", email_subject: `Invite ${index}`, is_read: false,
  }));

  function installFiltered() {
    listRequests = [];
    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.stubGlobal("fetch", vi.fn((url) => {
      const path = String(url);
      if (path.includes("/notifications?")) {
        const params = new URL(path, "http://test.invalid").searchParams;
        listRequests.push(params);
        // Every unread alert is interview-related, as in production.
        const rows = params.get("classification_group") === "selection" ? []
          : params.get("is_read") === "false" ? UNREAD_ROWS
          : params.get("priority") === "retry_pending" ? [] : UNREAD_ROWS;
        const limit = Number(params.get("limit") || 20);
        return response({ notifications: rows.slice(0, limit), total: rows.length });
      }
      if (path.includes("/summary")) return response({ summary: { visible_total: 7, ai_retry_pending: 0, unread: 7 } });
      if (path.includes("/candidates")) return response({ candidates: [] });
      return response({ status: "ok" });
    }));
  }

  beforeEach(() => installFiltered());

  it("shows all 7 unread invitations with no filters set", async () => {
    renderScreen();
    for (let index = 0; index < 7; index += 1) await screen.findByText(`Invite ${index}`);
    const tab = await screen.findByRole("tab", { name: /Unread Invitations/ });
    expect(tab.textContent).toContain("7");
  });

  it("counts each tab under the alert-type filter and says what the filter hides", async () => {
    renderScreen();
    await screen.findByText("Invite 0");
    fireEvent.change(screen.getByLabelText("Alert type filter"), { target: { value: "selection" } });
    await screen.findByText("None of the 7 in Unread Invitations match these filters.");
    const tab = screen.getByRole("tab", { name: /Unread Invitations/ });
    await waitFor(() => expect(tab.querySelector(".mail-alerts__count").textContent).toBe("0"));
    expect(tab).toHaveAttribute("title", "0 of 7 match the filters");
    // The count requests are the table's own, so a badge counts what the table holds.
    const counted = listRequests.filter((p) => p.get("limit") === "1");
    expect(counted.some((p) => p.get("is_read") === "false" && p.get("classification_group") === "selection" && !p.has("group_by"))).toBe(true);

    fireEvent.click(document.querySelector(".mail-empty-state .ui-reset-filters"));
    await screen.findByText("Invite 6");
    await waitFor(() => expect(tab.querySelector(".mail-alerts__count").textContent).toBe("7"));
    expect(tab).not.toHaveAttribute("title");
  });

  it("makes no extra count requests when no filter is set", async () => {
    renderScreen();
    await screen.findByText("Invite 0");
    expect(listRequests.every((p) => p.get("limit") === "20")).toBe(true);
  });
});

describe("a list that fails to load", () => {
  beforeEach(() => {
    vi.stubGlobal("WebSocket", FakeWebSocket);
    vi.stubGlobal("fetch", vi.fn((url) => {
      const path = String(url);
      if (path.includes("/notifications?")) return Promise.resolve({ ok: false, json: () => Promise.resolve({ detail: "Internal Server Error" }) });
      if (path.includes("/summary")) return response({ summary: { visible_total: 7, ai_retry_pending: 0, unread: 7 } });
      if (path.includes("/candidates")) return response({ candidates: [] });
      return response({ status: "ok" });
    }));
  });

  it("says it failed instead of 'All caught up' under a badge of 7", async () => {
    renderScreen();
    await screen.findByText("Mail alerts could not be loaded.");
    expect(screen.queryByText("No unread invitations. All caught up!")).toBeNull();
    expect(screen.getByRole("button", { name: "Retry" })).toBeInTheDocument();
  });
});
