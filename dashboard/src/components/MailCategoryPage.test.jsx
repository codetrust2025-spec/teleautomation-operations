/**
 * Selection Related / Interview Related, drawn to the approved mockup.
 *
 * Groups are Candidate + Company with counts from the server; expanding one
 * lists its history in the page's category only, newest first (6 Dec 2026:
 * a Selection card listed the candidate's Interview mail too); opening a
 * mail marks that one mail read and no other.
 */
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ConfirmProvider } from "../context/ConfirmContext.jsx";
import { captureLayout } from "../test/captureLayout.js";
import { MailCategoryPage, mailWhen } from "./MailCategoryPage.jsx";

// These cases cover the By Candidate view; All Mails is the default since 29 Nov.
beforeEach(() => window.localStorage.setItem("mailAlerts.selection.view", "candidates"));

class FakeWebSocket {
  static OPEN = 1;
  readyState = 1;
  constructor() { setTimeout(() => this.onopen?.(), 0); }
  send() {}
  close() { this.onclose?.(); }
}

const GROUPS = [
  {
    candidate_id: "c-ashok", company_key: "hcltech", candidate_name: "Ashok Rao",
    candidate_email: "ashok@example.com", company_name: "HCLTech", total: 3, unread: 2, read: 1,
    category_total: 3, category_unread: 2, category_read: 1,
    latest_at: "2026-11-11T11:22:31Z", latest_classification: "joining_confirmed", latest_status: "Joining Confirmed",
  },
  {
    candidate_id: "c-meera", company_key: "fractal analytics", candidate_name: "Meera Iyer",
    candidate_email: "meera@example.com", company_name: "Fractal Analytics", total: 8, unread: 0, read: 8,
    latest_at: "2026-10-29T03:34:30Z", latest_classification: "offer_received", latest_status: "Offer Received",
  },
];
// What the store holds for Ashok with HCLTech: three Selection mails and two
// Interview mails. Selection Related lists the three, never the two.
const HISTORY = [
  { id: "m3", candidate_id: "c-ashok", company_name: "HCLTech", email_subject: "Next Steps: Document Upload", classification: "joining_confirmed", candidate_status: "Joining Confirmed", is_read: false, email_received_at: "2026-11-11T11:22:31Z" },
  { id: "i2", candidate_id: "c-ashok", company_name: "HCLTech", email_subject: "Evaluation 2 Selection for 141850", classification: "post_interview_shortlisted", candidate_status: "Shortlisted After Interview", is_read: false, email_received_at: "2026-11-11T08:00:00Z" },
  { id: "m2", candidate_id: "c-ashok", company_name: "HCLTech", email_subject: "Offer letter for 141850", classification: "offer_received", candidate_status: "Offer Received", is_read: false, email_received_at: "2026-11-11T05:00:00Z" },
  { id: "i1", candidate_id: "c-ashok", company_name: "HCLTech", email_subject: "Interview slot for 141850", classification: "interview_confirmed", candidate_status: "Interview Confirmed", is_read: true, email_received_at: "2026-11-10T09:00:00Z" },
  { id: "m1", candidate_id: "c-ashok", company_name: "HCLTech", email_subject: "Selection for 141850", classification: "job_selection_confirmed", candidate_status: "Job Selection Confirmed", is_read: true, email_received_at: "2026-11-10T05:00:00Z" },
];
const SELECTION_HISTORY = HISTORY.filter((row) => row.id.startsWith("m"));
// The server's split (recruitment_mail_store INTERVIEW_RELATED_CLASSIFICATIONS),
// written out here rather than taken from the screen's own copy.
const INTERVIEW_KINDS = new Set(["interview_shortlisted", "interview_confirmed", "interview_rescheduled", "interview_cancelled",
  "interview_needs_reading", "post_interview_shortlisted", "final_round_cleared"]);
const kindOf = (row) => (row.classification === "recruitment_walkin" ? "" : INTERVIEW_KINDS.has(row.classification) ? "interview" : "selection");
const INTERVIEW_EMAILS = [
  { id: "i2", candidate_id: "c-ravi", candidate_name: "Ravi Kumar", company_name: "Capgemini", job_role: "Analyst", email_subject: "Interview confirmed for 14 Nov", classification: "interview_confirmed", candidate_status: "Interview Confirmed", verified_status: "Interview Confirmed", is_read: false, email_received_at: "2026-11-11T09:00:00Z" },
  { id: "i1", candidate_id: "c-ravi", candidate_name: "Ravi Kumar", company_name: "Capgemini", email_subject: "You are shortlisted for interview", classification: "interview_shortlisted", candidate_status: "Interview Shortlisted", is_read: true, email_received_at: "2026-11-10T09:00:00Z" },
  { id: "i0", candidate_id: "c-ashok", candidate_name: "Ashok Rao", company_name: "HCLTech", company_source: "booking", email_subject: "Interview slot", classification: "interview_confirmed", is_read: true, email_received_at: "2026-11-09T09:00:00Z" },
];
const SELECTION_EMAILS = [
  { id: "s2", candidate_id: "c-meera", candidate_name: "Meera Iyer", company_name: "Fractal Analytics", email_subject: "Offer letter: Data Scientist", classification: "offer_received", candidate_status: "Offer Received", verified_status: "Offer Received", is_read: false, email_received_at: "2026-11-11T10:00:00Z" },
  { id: "s1", candidate_id: "c-ashok", candidate_name: "Ashok Rao", company_name: "HCLTech", email_subject: "Next Steps: Document Upload", classification: "joining_confirmed", candidate_status: "Joining Confirmed", is_read: true, email_received_at: "2026-11-11T09:30:00Z" },
];
const COUNTS = { unread: 2, retry: 0, all: 27 };

let calls = [];
let readIds = new Set();
const respond = (body) => Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
// `stale`: a server that ignores the history's category, as the one before
// 6 Dec 2026 did; the page must still list and mark this category only.
function install({ groups = GROUPS, history = HISTORY, emailTotal = null, stale = false } = {}) {
  calls = [];
  readIds = new Set();
  vi.stubGlobal("WebSocket", FakeWebSocket);
  vi.stubGlobal("fetch", vi.fn((url, options = {}) => {
    const path = String(url);
    calls.push({ path, method: options.method || "GET" });
    const params = new URL(path, "http://test.invalid").searchParams;
    const readNow = (row) => row.is_read || readIds.has(row.id);
    if ((options.method || "GET") === "POST" && path.endsWith("/read")) readIds.add(path.split("/").at(-2));
    if (path.includes("/mail-monitoring/emails?")) {
      // Each page's own category, as the server lists it.
      const rows = [...INTERVIEW_EMAILS, ...SELECTION_EMAILS].filter((row) => kindOf(row) === params.get("classification_group"))
        .map((row) => ({ ...row, is_read: readNow(row) }))
        .filter((row) => params.get("is_read") === null || String(row.is_read) === params.get("is_read"));
      return respond({ emails: rows, total: emailTotal ?? rows.length, companies: [{ key: "capgemini", name: "Capgemini", count: 2 }, { key: "hcltech", name: "HCLTech", count: 1 }] });
    }
    if (path.includes("/groups/emails")) {
      const rows = history.filter((row) => stale || kindOf(row) === params.get("classification_group"));
      return respond({ notifications: rows.map((row) => ({ ...row, is_read: readNow(row) })), total: rows.length });
    }
    if (path.includes("/groups?")) {
      // The server's counts follow what has been read, as production's do,
      // and count the page's category only.
      const own = history.filter((row) => kindOf(row) === params.get("classification_group"));
      const unread = own.filter((row) => !readNow(row)).length;
      const live = groups.map((group) => (group.candidate_id === "c-ashok"
        ? { ...group, total: own.length, unread, read: own.length - unread,
          category_total: own.length, category_unread: unread, category_read: own.length - unread }
        : group));
      return respond({ groups: live, total: live.length, companies: [{ key: "hcltech", name: "HCLTech", count: 3 }] });
    }
    if (path.includes("/summary")) return respond({ summary: { unread: 79, selection_unread: 2, interview_unread: 77 } });
    if (path.includes("/category-counts?")) {
      return respond({ counts: { unread: COUNTS.unread, opened: COUNTS.all - COUNTS.unread, retry: COUNTS.retry, booking: 0, all: COUNTS.all } });
    }
    if (path.includes("/notifications?")) {
      const total = params.get("is_read") === "false" ? COUNTS.unread : params.get("priority") ? COUNTS.retry : COUNTS.all;
      return respond({ notifications: [], total });
    }
    if (path.includes("/api/ai-recruitment/events/")) return respond({ event: null });
    if (/\/notifications\/[^/]+\/email$/.test(path)) {
      const id = path.split("/").at(-2);
      return respond({
        email: { subject: `Subject of ${id}`, sender_name: "Recruiter", sender_email: "hr@example.com",
          recipient_email: "ashok@example.com", sent_at: "2026-11-11T05:00:00Z", body: `Body of mail ${id}.`, body_html: "" },
        gmail: { message_id: `msg-${id}`, thread_id: `thr-${id}`, account: "ashok@example.com" },
      });
    }
    return respond({ status: "ok" });
  }));
}
const renderPage = (category = "selection") => render(<ConfirmProvider><MailCategoryPage category={category} /></ConfirmProvider>);
const groupsRequests = () => calls.filter((c) => c.path.includes("/groups?")).map((c) => new URL(c.path, "http://test.invalid").searchParams);

// Selection Related, 24 Nov: one card per candidate, each company's card inside
// it. Opening the candidate shows them; a single company's emails open with it.
async function companyCard(name) {
  const candidate = await screen.findByRole("article", { name: name.split(", ")[0] });
  const open = within(candidate).getByRole("button", { name: /companies and emails for/ });
  if (open.getAttribute("aria-expanded") !== "true") fireEvent.click(open);
  return screen.findByRole("article", { name });
}
const showEmails = (card) => {
  const button = within(card).getByRole("button", { name: /(Show|Hide) emails for/ });
  if (button.getAttribute("aria-expanded") !== "true") fireEvent.click(button);
};

beforeEach(() => install());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("the counters are the tabs", () => {
  it("show the category's real counts and open on All Alerts", async () => {
    renderPage();
    const tabs = await screen.findByRole("tablist", { name: "Selection Related tabs" });
    await waitFor(() => expect(within(tabs).getByRole("tab", { name: /All Alerts/ }).textContent).toContain("27"));
    expect(within(tabs).getByRole("tab", { name: /Unread/ }).textContent).toContain("2");
    expect(within(tabs).getByRole("tab", { name: /All Alerts/ })).toHaveAttribute("aria-selected", "true");
    expect(groupsRequests().at(-1).get("classification_group")).toBe("selection");
  });

  it("Unread asks for groups with unread mail of this category", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("tab", { name: /Unread/ }));
    await waitFor(() => expect(groupsRequests().at(-1).get("is_read")).toBe("false"));
    expect(groupsRequests().at(-1).get("classification_group")).toBe("selection");
  });
});

describe("a Candidate + Company card", () => {
  it("shows total, unread and read, and the latest verified status", async () => {
    renderPage();
    const card = await companyCard("Ashok Rao, HCLTech");
    const candidate = screen.getByRole("article", { name: "Ashok Rao" });
    // The card counts Selection mail, like the counters and the history.
    // HCLTech is Ashok's only company: the counts are on his card, once (6 Dec).
    expect(within(candidate).getAllByLabelText("3 Selection alerts")).toHaveLength(1);
    expect([...candidate.querySelectorAll(".mcp-pill--new")].map((p) => p.textContent)).toEqual(["2 unread"]);
    expect(card.querySelector(".mcp-group__badges")).toBeNull();
    // Opened is the count less unread: not shown again (24 Nov).
    expect(candidate.querySelector(".mcp-group__opened")).toBeNull();
    expect(within(candidate).getAllByTitle("Latest verified status").map((p) => p.textContent)).toEqual(["Joining Confirmed"]);
    // Two candidate cards, and no "2 Candidates" line above them.
    expect(document.querySelectorAll(".mcp-list > .mcp-group--candidate")).toHaveLength(2);
    expect(screen.queryByText(/^\d+ Candidates?$/)).toBeNull();
    // The server pages by candidate and returns all of their companies.
    expect(groupsRequests().at(-1).get("group_by")).toBe("candidate");
  });

  it("shows the status the mail states, not an unproven Joining Confirmed", async () => {
    install({
      groups: [{ ...GROUPS[0], latest_status: "Background Verification", latest_status_evidence: "different step" }],
      history: [{ ...HISTORY[0], verified_status: "Background Verification", status_evidence: "different step" }],
    });
    renderPage();
    const card = await companyCard("Ashok Rao, HCLTech");
    const candidate = screen.getByRole("article", { name: "Ashok Rao" });
    expect(candidate.querySelector(".mcp-group__head .mcp-pill--status").getAttribute("title")).toMatch(/states this step, not the detected label/);
    expect(candidate.querySelector(".mcp-group__head .mcp-pill--status").textContent).toBe("Background Verification");
    expect(card.querySelector(".mcp-pill--status")).toBeNull();
    showEmails(card);
    const list = await within(card).findByRole("list", { name: "Emails, newest first" });
    await waitFor(() => expect(list.textContent).toContain("Selection · Background Verification"));
    expect(list.textContent).not.toContain("Joining Confirmed");
  });

  it("expands to the group's Selection mail only, newest first", async () => {
    renderPage();
    const card = await companyCard("Ashok Rao, HCLTech");
    showEmails(card);
    const list = await within(card).findByRole("list", { name: "Emails, newest first" });
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(3));
    const history = new URL(calls.find((c) => c.path.includes("/groups/emails")).path, "http://test.invalid").searchParams;
    expect(Object.fromEntries(history)).toEqual({ candidate_id: "c-ashok", company_key: "hcltech", classification_group: "selection" });
    const items = within(list).getAllByRole("listitem");
    expect(items.map((li) => li.querySelector(".mcp-mail__subject").textContent)).toEqual(SELECTION_HISTORY.map((m) => m.email_subject));
    expect(items[0].className).toContain("mcp-mail--unread");
    expect(items[2].className).toContain("mcp-mail--read");
    expect(items[0].textContent).toContain("Unread");
    expect(items[2].textContent).toContain("Opened");
    expect(items[0].textContent).toContain("Selection · Joining Confirmed");
    expect(items[1].textContent).toContain("Selection · Offer Received");
    // No Interview mail, and no line counting one (6 Dec 2026).
    expect(card.textContent).not.toMatch(/Interview|Evaluation|All emails with/);
    expect(card.querySelector(".mcp-history__summary")).toBeNull();
    captureLayout("mail-category-expanded", document.querySelector(".mcp"));
  });

  it("opening a mail marks only that mail read", async () => {
    renderPage();
    const card = await companyCard("Ashok Rao, HCLTech");
    showEmails(card);
    const list = await within(card).findByRole("list", { name: "Emails, newest first" });
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(3));
    fireEvent.click(within(list).getByRole("button", { name: "Unread: Offer letter for 141850" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual(["/api/mail-monitoring/notifications/m2/read"]));
    const items = within(list).getAllByRole("listitem");
    expect(items[1].className).toContain("mcp-mail--read");
    expect(items[0].className).toContain("mcp-mail--unread");
    // The card's unread drops with it: the history is exactly the card's mail.
    await waitFor(() => expect(screen.getByRole("article", { name: "Ashok Rao" }).querySelector(".mcp-pill--new").textContent).toBe("1 unread"));
    // The mail opens inside the card, not in Gmail and not in a dialog.
    const reading = await within(card).findByRole("region", { name: "Email: Offer letter for 141850" });
    await waitFor(() => expect(reading.textContent).toContain("Body of mail m2."));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("filters", () => {
  it("search, company and status narrow the groups and keep the category", async () => {
    renderPage();
    await companyCard("Ashok Rao, HCLTech");
    fireEvent.change(screen.getByLabelText("Search notifications"), { target: { value: "Ashok" } });
    fireEvent.change(screen.getByLabelText("Company filter"), { target: { value: "hcltech" } });
    fireEvent.change(screen.getByLabelText("Status filter"), { target: { value: "joining_confirmed" } });
    await waitFor(() => {
      const last = groupsRequests().at(-1);
      expect(last.get("search")).toBe("Ashok");
      expect(last.get("company_key")).toBe("hcltech");
      expect(last.get("classification")).toBe("joining_confirmed");
      expect(last.get("classification_group")).toBe("selection");
    });
    const statuses = [...screen.getByLabelText("Status filter").options].map((o) => o.value);
    expect(statuses).not.toContain("interview_confirmed");
  });

  it("an empty Selection page names what Selection holds", async () => {
    install({ groups: [] });
    renderPage();
    await screen.findByText("No selection alerts yet.");
    captureLayout("mail-category-empty", document.querySelector(".mcp"));
  });

  it("the Interview page carries its own bell controls; Selection its alarm", async () => {
    renderPage("interview");
    expect(await screen.findByRole("group", { name: "Interview alert sound" })).toBeInTheDocument();
    cleanup();
    renderPage("selection");
    expect(await screen.findByRole("group", { name: "Selection alarm sound" })).toBeInTheDocument();
    captureLayout("mail-category", document.querySelector(".mcp"));
  });
});

describe("reading mail in the app", () => {
  it("tapping anywhere on the candidate's card opens their emails, and again closes it", async () => {
    renderPage();
    const candidate = await screen.findByRole("article", { name: "Ashok Rao" });
    // The address is an Email icon (15 Dec 2026): it opens mail, not the card.
    const email = within(candidate).getByRole("link", { name: "Email Ashok Rao" });
    expect(email).toHaveAttribute("href", "mailto:ashok@example.com");
    expect(candidate.textContent).not.toContain("ashok@example.com");
    email.addEventListener("click", (event) => event.preventDefault());
    fireEvent.click(email);
    expect(within(candidate).queryByRole("list", { name: "Emails, newest first" })).toBeNull();
    fireEvent.click(candidate.querySelector(".mcp-group__meta"));
    expect(await within(candidate).findByRole("list", { name: "Emails, newest first" })).toBeInTheDocument();
    fireEvent.click(candidate.querySelector(".mcp-group__name"));
    await waitFor(() => expect(within(candidate).queryByRole("list", { name: "Emails, newest first" })).toBeNull());
  });

  it("Gmail is an optional link inside the opened mail, never the default", async () => {
    renderPage();
    const card = await companyCard("Ashok Rao, HCLTech");
    showEmails(card);
    const list = await within(card).findByRole("list", { name: "Emails, newest first" });
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(3));
    // Nothing on the card or the list links to Gmail until a mail is opened.
    expect(card.querySelector('a[href*="mail.google.com"]')).toBeNull();
    fireEvent.click(within(list).getByRole("button", { name: "Opened: Selection for 141850" }));
    const gmail = await within(card).findByRole("link", { name: /Open in Gmail/ });
    expect(gmail.getAttribute("href")).toBe("https://mail.google.com/mail/u/?authuser=ashok%40example.com#all/thr-m1");
    expect(gmail).toHaveAttribute("target", "_blank");
    captureLayout("mail-category-reading", document.querySelector(".mcp"));
    // Already read: opening it posts nothing.
    expect(calls.filter((c) => c.method === "POST")).toEqual([]);
    // Opening it again closes it.
    fireEvent.click(within(list).getByRole("button", { name: "Opened: Selection for 141850" }));
    await waitFor(() => expect(within(card).queryByRole("link", { name: /Open in Gmail/ })).toBeNull());
  });

  it("iPhone Safari does not turn addresses into mail links", async () => {
    const { readFileSync } = await import("node:fs");
    const { dirname, join } = await import("node:path");
    const { fileURLToPath } = await import("node:url");
    const html = readFileSync(join(dirname(fileURLToPath(import.meta.url)), "..", "..", "index.html"), "utf-8");
    expect(html).toMatch(/<meta name="format-detection" content="[^"]*email=no/);
  });
});

describe("unread counts", () => {
  it("Mark all as read marks this page's unread mail and no other", async () => {
    renderPage();
    const card = await companyCard("Ashok Rao, HCLTech");
    showEmails(card);
    await waitFor(() => expect(within(card).getAllByRole("listitem")).toHaveLength(3));
    fireEvent.click(within(card).getByRole("button", { name: "Mark all as read" }));
    await waitFor(() => expect(screen.getByRole("article", { name: "Ashok Rao" }).querySelector(".mcp-pill--new")).toBeNull());
    // i2 is unread too, but it is Interview mail: Interview Related keeps it unread.
    expect(calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual([
      "/api/mail-monitoring/notifications/m3/read", "/api/mail-monitoring/notifications/m2/read"]);
  });

  it("a response holding the other page's mail lists and marks none of it", async () => {
    install({ stale: true });
    renderPage();
    const card = await companyCard("Ashok Rao, HCLTech");
    showEmails(card);
    await waitFor(() => expect(within(card).getAllByRole("listitem")).toHaveLength(3));
    expect(within(card).getAllByRole("listitem").map((li) => li.querySelector(".mcp-mail__subject").textContent))
      .toEqual(SELECTION_HISTORY.map((m) => m.email_subject));
    expect(card.textContent).not.toMatch(/Interview|Evaluation/);
    fireEvent.click(within(card).getByRole("button", { name: "Mark all as read" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST")).toHaveLength(2));
    expect(calls.filter((c) => c.method === "POST").map((c) => c.path.split("/").at(-2))).toEqual(["m3", "m2"]);
  });

  it("logo text is the company's first word, whole", async () => {
    const { logoText } = await import("./MailCategoryPage.jsx");
    expect(logoText("Fractal Analytics Private Limited")).toBe("Fractal");
    expect(logoText("VHS Professional Services Pvt. Ltd")).toBe("VHS");
    expect(logoText("HCLTech")).toBe("HCLTech");
    expect(logoText("Onni Global Services India Pvt Ltd")).toBe("Onni");
  });
});

describe("the compact mockup", () => {
  it("counts Unread, Opened, AI Retry, Booking failed and All Alerts in one row; Opened asks for read mail", async () => {
    renderPage();
    const tabs = await screen.findByRole("tablist", { name: "Selection Related tabs" });
    expect(within(tabs).getAllByRole("tab").map((t) => t.querySelector(".ui-tabs__label").textContent))
      .toEqual(["Unread", "Opened", "AI Retry", "Booking failed", "All Alerts"]);
    fireEvent.click(within(tabs).getByRole("tab", { name: /Opened/ }));
    await waitFor(() => expect(groupsRequests().at(-1).get("is_read")).toBe("true"));
  });

  it("downloads Excel or JSON from one Download menu", async () => {
    renderPage();
    const button = await screen.findByRole("button", { name: /Download/ });
    await waitFor(() => expect(button).not.toBeDisabled());
    fireEvent.click(button);
    const menu = screen.getByRole("menu", { name: "Download format" });
    expect(within(menu).getAllByRole("menuitem").map((b) => b.textContent)).toEqual(["Excel (27)", "JSON (27)"]);
  });

  it("has no Mute/Unmute text toggle: mute and test are icon buttons", async () => {
    renderPage();
    const sound = await screen.findByRole("group", { name: "Selection alarm sound" });
    expect(within(sound).queryByText(/^(Mute|Unmute|ON|OFF)$/)).toBeNull();
    const mute = within(sound).getByRole("button", { name: "Mute selection alarm" });
    expect(mute).toHaveAttribute("aria-pressed", "false");
    expect(within(sound).getByRole("slider", { name: "Selection alarm volume" })).toBeInTheDocument();
    expect(within(sound).getByRole("button", { name: "Test alarm" })).toBeInTheDocument();
  });

  it("drops the helper description", async () => {
    renderPage();
    await screen.findByRole("tablist", { name: "Selection Related tabs" });
    expect(screen.queryByText(/Selected, offers, joining/)).toBeNull();
  });
});

describe("dates", () => {
  it("read as Today, Yesterday or the day, in IST", () => {
    const now = new Date("2026-11-11T12:00:00Z");
    expect(mailWhen("2026-11-11T04:28:00Z", now)).toBe("Today, 09:58 AM");
    expect(mailWhen("2026-11-10T12:50:00Z", now)).toBe("Yesterday, 06:20 PM");
    expect(mailWhen("2026-11-02T05:45:00Z", now)).toBe("Mon, 2 Nov, 11:15 AM");
  });
});

describe("Interview Related: one card per email", () => {
  const emailRequests = () => calls.filter((c) => c.path.includes("/mail-monitoring/emails?")).map((c) => new URL(c.path, "http://test.invalid").searchParams);

  it("shows every email as its own card, with no group counts or expand control", async () => {
    renderPage("interview");
    const cards = await screen.findAllByRole("article");
    expect(cards).toHaveLength(3);
    // Two mails of one candidate with one company are two cards.
    expect(cards.filter((c) => c.textContent.includes("Ravi Kumar"))).toHaveLength(2);
    const first = cards[0];
    expect(first.textContent).toContain("Capgemini");
    expect(first.textContent).toContain("Interview confirmed for 14 Nov");
    expect(first.textContent).toContain("Interview Confirmed");
    expect(first.querySelector(".mcp-state").textContent).toBe("Unread");
    expect(cards[1].querySelector(".mcp-state").textContent).toBe("Opened");
    expect(document.querySelector(".mcp-group, .mcp-chevron, .mcp-pill--count")).toBeNull();
    expect(screen.queryByRole("button", { name: /Show emails/ })).toBeNull();
    // The list is not titled or counted again above the cards: the tab counts it.
    expect(screen.queryByText(/^\d+ Emails?$/)).toBeNull();
    expect(screen.queryByRole("heading", { name: /Interview Alerts/ })).toBeNull();
    expect(emailRequests().at(-1).get("classification_group")).toBe("interview");
  });

  it("opening an email reads it in the card and marks only that one read", async () => {
    renderPage("interview");
    fireEvent.click(await screen.findByRole("button", { name: /^Unread: Interview confirmed for 14 Nov/ }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual(["/api/mail-monitoring/notifications/i2/read"]));
    const reading = await screen.findByRole("region", { name: "Email: Interview confirmed for 14 Nov" });
    await waitFor(() => expect(reading.textContent).toContain("Body of mail i2."));
    const card = reading.closest("article");
    await waitFor(() => expect(card.querySelector(".mcp-state").textContent).toBe("Opened"));
  });

  it("tabs, search, company and status filter the emails", async () => {
    renderPage("interview");
    await screen.findAllByRole("article");
    fireEvent.click(screen.getByRole("tab", { name: /Unread/ }));
    await waitFor(() => expect(screen.getAllByRole("article")).toHaveLength(1));
    fireEvent.change(screen.getByLabelText("Search notifications"), { target: { value: "Ravi" } });
    fireEvent.change(screen.getByLabelText("Company filter"), { target: { value: "hcltech" } });
    fireEvent.change(screen.getByLabelText("Status filter"), { target: { value: "interview_confirmed" } });
    await waitFor(() => {
      const last = emailRequests().at(-1);
      expect(last.get("is_read")).toBe("false");
      expect(last.get("search")).toBe("Ravi");
      expect(last.get("company_key")).toBe("hcltech");
      expect(last.get("classification")).toBe("interview_confirmed");
      expect(last.get("classification_group")).toBe("interview");
    });
    // The company options still come from the server's employer list.
    expect([...screen.getByLabelText("Company filter").options].map((o) => o.value)).toContain("hcltech");
  });

  it("Selection Related keeps its Candidate + Company cards", async () => {
    renderPage("selection");
    expect(await companyCard("Ashok Rao, HCLTech")).toBeInTheDocument();
    expect(calls.some((c) => c.path.includes("/mail-monitoring/emails?"))).toBe(false);
  });

  it("a company resolved from evidence says where it came from; a stored one does not", async () => {
    renderPage("interview");
    const cards = await screen.findAllByRole("article");
    expect(cards[2].querySelector(".mcp-email__company").getAttribute("title")).toBe("HCLTech — from this interview's booking");
    expect(cards[0].querySelector(".mcp-email__company").getAttribute("title")).toBe("Capgemini");
    // The company options come from the emails endpoint, resolved names included.
    expect([...screen.getByLabelText("Company filter").options].map((o) => o.textContent)).toEqual(["All Companies", "Capgemini", "HCLTech"]);
    expect(calls.some((c) => c.path.includes("/groups?"))).toBe(false);
  });
});

describe("Interview Related: page size", () => {
  const emailRequests = () => calls.filter((c) => c.path.includes("/mail-monitoring/emails?")).map((c) => new URL(c.path, "http://test.invalid").searchParams);
  afterEach(() => { try { window.localStorage.clear(); } catch { /* none */ } });

  it("asks for 10 emails a page by default", async () => {
    renderPage("interview");
    await screen.findAllByRole("article");
    expect(emailRequests().at(-1).get("limit")).toBe("10");
  });

  it("falls back to 10 when the stored choice is not one it offers", async () => {
    window.localStorage.setItem("mailAlerts.interview.pageSize", "500");
    renderPage("interview");
    await screen.findAllByRole("article");
    expect(emailRequests().at(-1).get("limit")).toBe("10");
  });

  it("offers 10 or 20 per page; 20 asks for 20 and starts again at the first page", async () => {
    install({ emailTotal: 57 });
    renderPage("interview");
    await screen.findAllByRole("article");
    const size = screen.getByLabelText("Emails per page");
    expect([...size.options].map((o) => o.value)).toEqual(["10", "20"]);
    expect(size.value).toBe("10");
    expect(screen.getByText(/1–10 of 57/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(emailRequests().at(-1).get("offset")).toBe("10"));
    fireEvent.change(screen.getByLabelText("Emails per page"), { target: { value: "20" } });
    await waitFor(() => {
      const last = emailRequests().at(-1);
      expect(last.get("limit")).toBe("20");
      expect(last.get("offset")).toBe("0");
    });
    expect(await screen.findByText(/1–20 of 57/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(emailRequests().at(-1).get("offset")).toBe("20"));
  });

  it("remembers the choice on this device", async () => {
    install({ emailTotal: 57 });
    renderPage("interview");
    await screen.findAllByRole("article");
    fireEvent.change(screen.getByLabelText("Emails per page"), { target: { value: "20" } });
    await waitFor(() => expect(emailRequests().at(-1).get("limit")).toBe("20"));
    cleanup();
    install({ emailTotal: 57 });
    renderPage("interview");
    await screen.findAllByRole("article");
    expect(emailRequests().at(-1).get("limit")).toBe("20");
    expect(screen.getByLabelText("Emails per page").value).toBe("20");
  });

  it("the size control shows once there is more than the smallest page", async () => {
    install({ emailTotal: 15 });
    renderPage("interview");
    await screen.findAllByRole("article");
    expect(screen.getByLabelText("Emails per page")).toBeInTheDocument();
    cleanup();
    install({ emailTotal: 3 });
    renderPage("interview");
    await screen.findAllByRole("article");
    expect(screen.queryByLabelText("Emails per page")).toBeNull();
  });

  it("Selection keeps its fixed page of 20 groups and has no size control", async () => {
    renderPage("selection");
    await companyCard("Ashok Rao, HCLTech");
    expect(groupsRequests().at(-1).get("limit")).toBe("20");
    expect(screen.queryByLabelText("Emails per page")).toBeNull();
  });
});

// Selection Related, 29 Nov: All Mails lists every alert mail on its own,
// newest first, whatever candidate or company it is for. It is the default;
// By Candidate is one tap away and the choice is kept on the device.
describe("Selection Related: All Mails or By Candidate", () => {
  const emailRequests = () => calls.filter((c) => c.path.includes("/mail-monitoring/emails?")).map((c) => new URL(c.path, "http://test.invalid").searchParams);
  beforeEach(() => window.localStorage.removeItem("mailAlerts.selection.view"));

  it("opens on All Mails, each Selection mail its own card; By Candidate groups them", async () => {
    renderPage();
    const views = await screen.findByRole("tablist", { name: "Show alerts" });
    expect(within(views).getByRole("tab", { name: /All Mails/ })).toHaveAttribute("aria-selected", "true");
    await waitFor(() => expect(emailRequests().at(-1)?.get("classification_group")).toBe("selection"));
    expect(await screen.findByText("Offer letter: Data Scientist")).toBeInTheDocument();
    expect(await screen.findAllByRole("article")).toHaveLength(2);
    expect(screen.queryByText(/^\d+ Emails?$/)).toBeNull();
    // Selection mail only: no interview is listed here (6 Dec 2026).
    expect(screen.queryByText("Interview confirmed for 14 Nov")).toBeNull();

    fireEvent.click(within(views).getByRole("tab", { name: /By Candidate/ }));
    await screen.findByRole("article", { name: /Ashok Rao/ });
    expect(window.localStorage.getItem("mailAlerts.selection.view")).toBe("candidates");
  });

  it("keeps the tile filter in All Mails, and Interview Related has no switch", async () => {
    renderPage();
    fireEvent.click(await screen.findByRole("tab", { name: /Unread/ }));
    await waitFor(() => expect(emailRequests().at(-1)?.get("is_read")).toBe("false"));
    cleanup();
    renderPage("interview");
    await screen.findByText("Interview confirmed for 14 Nov");
    expect(screen.queryByRole("tablist", { name: "Show alerts" })).toBeNull();
  });
});
