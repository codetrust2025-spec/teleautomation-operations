// Selection / Interview Related, 6 Dec 2026: every active filter reaches the
// counters, the list, the cards, their history and the download. Production,
// Selection Related, company Hitachi: the list held 15 alerts while the
// counters, the Download menu and the Excel and JSON files held 71 -- the
// counters and the download were asked without the company.
//
// The fake server below filters exactly by what each request carries, as the
// real one does: a request that leaves a filter out gets the unfiltered rows,
// as production's did. Names are invented.
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MobilePageProvider, useMobilePageState } from "./mobile/MobilePage.jsx";
import { ConfirmProvider } from "../context/ConfirmContext.jsx";
import { MailCategoryPage } from "./MailCategoryPage.jsx";

// The server's split (recruitment_mail_store INTERVIEW_RELATED_CLASSIFICATIONS).
const INTERVIEW_KINDS = new Set(["interview_shortlisted", "interview_confirmed", "interview_rescheduled", "interview_cancelled",
  "interview_needs_reading", "post_interview_shortlisted", "final_round_cleared"]);
const kindOf = (row) => (row.classification === "recruitment_walkin" ? "" : INTERVIEW_KINDS.has(row.classification) ? "interview" : "selection");

const COMPANIES = { hitachi: "Hitachi", fractal: "Fractal Analytics", contoso: "Contoso", fabrikam: "Fabrikam", "": "" };
const PEOPLE = { pooja: "Pooja Fakename", arun: "Arun Testcase", meera: "Meera Fakename", ravi: "Ravi Testcase", sana: "Sana Fakename" };
const SELECTION_KINDS = ["offer_received", "joining_confirmed", "selection_needs_reading", "document_verification"];
const SUBJECTS = ["Offer letter", "Joining date", "Documents pending", "BGV form"];

// Production's shape: 71 Selection alerts, 15 at Hitachi; Interview mail beside them.
const ALERTS = [];
const alert = (id, who, company, classification, n, over = {}) => ALERTS.push({
  id, candidate_id: `c-${who}`, candidate_name: PEOPLE[who], candidate_email: `${who}@example.com`,
  company_key: company, company_name: COMPANIES[company], classification, candidate_status: "",
  email_subject: over.subject || SUBJECTS[n % 4], is_read: n % 3 !== 0, priority: n % 7 === 5 ? "retry_pending" : "normal",
  email_received_at: new Date(Date.UTC(2026, 11, 5, 12) - n * 3600e3).toISOString(), ...over,
});
for (let n = 0; n < 15; n += 1) alert(`s-hit-${n}`, n < 12 ? "pooja" : "arun", "hitachi", SELECTION_KINDS[n % 4], n);
const others = [["fractal", "meera"], ["contoso", "ravi"], ["fabrikam", "sana"], ["", "sana"]];
// Their offers say "Offer letter" too, so a search or status without the company finds them.
for (let n = 0; n < 56; n += 1) alert(`s-oth-${n}`, others[n % 4][1], others[n % 4][0], SELECTION_KINDS[(n + 1) % 4], 20 + n, { subject: SUBJECTS[(n + 1) % 4] });
for (let n = 0; n < 20; n += 1) {
  alert(`i-${n}`, ["pooja", "meera"][n % 2], ["hitachi", "fractal"][n % 2], ["interview_confirmed", "interview_shortlisted"][Math.floor(n / 2) % 2], 90 + n,
    { subject: "Interview invite" });
}

// What the real server selects for a request: exactly the filters it names.
function select(params) {
  const search = (params.get("search") || "").toLowerCase();
  return ALERTS.filter((row) => kindOf(row) === params.get("classification_group"))
    .filter((row) => !params.get("company_key") || row.company_key === params.get("company_key"))
    .filter((row) => !params.get("classification") || row.classification === params.get("classification"))
    .filter((row) => !search || `${row.candidate_name} ${row.company_name} ${row.email_subject}`.toLowerCase().includes(search))
    .filter((row) => params.get("is_read") === null || String(row.is_read) === params.get("is_read"))
    .filter((row) => !params.get("priority") || row.priority === params.get("priority"));
}
const TILES = { unread: { is_read: "false" }, opened: { is_read: "true" }, retry: { priority: "retry_pending" }, booking: { priority: "booking_failed" }, all: {} };

let server;
function serve() {
  server = { calls: [], downloads: [] };
  vi.stubGlobal("fetch", vi.fn(async (url) => {
    const path = String(url);
    server.calls.push(path);
    // A test may hold the page's reads (not the download) to see it between
    // a filter change and the counts it brings.
    if (server.gate && !path.includes("/export?")) await server.gate;
    const params = new URL(path, "http://test.invalid").searchParams;
    const json = (body, headers = {}) => new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json", ...headers } });
    const companies = Object.entries(COMPANIES).filter(([key]) => key).map(([key, name]) => ({ key, name, count: 1 }));
    if (path.includes("/mail-monitoring/export?")) {
      const rows = select(params);
      server.downloads.push({ params, ids: rows.map((row) => row.id) });
      return json({ total_records: rows.length, records: rows.map((row) => ({ notification_id: row.id })) },
        { "Content-Disposition": `attachment; filename="mail_alerts.${params.get("format")}"` });
    }
    if (path.includes("/category-counts?")) {
      return json({ counts: Object.fromEntries(Object.entries(TILES).map(([tile, extra]) => {
        const scoped = new URLSearchParams(params);
        for (const [key, value] of Object.entries(extra)) scoped.set(key, value);
        return [tile, select(scoped).length];
      })) });
    }
    if (path.includes("/mail-monitoring/emails?")) {
      const rows = select(params);
      const offset = Number(params.get("offset") || 0);
      return json({ emails: rows.slice(offset, offset + Number(params.get("limit") || 20)), total: rows.length, companies });
    }
    if (path.includes("/groups/emails?")) {
      const rows = select(params).filter((row) => row.candidate_id === params.get("candidate_id") && row.company_key === params.get("company_key"));
      return json({ notifications: rows, total: rows.length });
    }
    if (path.includes("/groups?")) {
      const byKey = new Map();
      for (const row of select(params)) {
        const key = `${row.candidate_id}|${row.company_key}`;
        if (!byKey.has(key)) byKey.set(key, { candidate_id: row.candidate_id, candidate_name: row.candidate_name, candidate_email: row.candidate_email,
          company_key: row.company_key, company_name: row.company_name, total: 0, unread: 0, latest_at: row.email_received_at,
          latest_classification: row.classification, latest_status: "", latest_subject: row.email_subject });
        const group = byKey.get(key);
        group.total += 1; group.unread += row.is_read ? 0 : 1;
      }
      const groups = [...byKey.values()].map((group) => ({ ...group, read: group.total - group.unread,
        category_total: group.total, category_unread: group.unread, category_read: group.total - group.unread }));
      return json({ groups, total: new Set(groups.map((group) => group.candidate_id)).size, companies });
    }
    if (path.includes("/notifications?")) return json({ notifications: [], total: select(params).length });
    if (path.includes("/summary")) return json({ summary: {} });
    return json({ status: "ok" });
  }));
}

class FakeWebSocket {
  static OPEN = 1;
  readyState = 1;
  constructor() { setTimeout(() => this.onopen?.(), 0); }
  send() {}
  close() { this.onclose?.(); }
}

beforeEach(() => { vi.stubGlobal("WebSocket", FakeWebSocket); serve(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.localStorage.clear(); });

const renderPage = (category, view) => {
  if (view) window.localStorage.setItem("mailAlerts.selection.view", view);
  return render(<ConfirmProvider><MailCategoryPage category={category} /></ConfirmProvider>);
};
const tile = (name) => within(screen.getByRole("tablist", { name: /Related tabs$/ })).getByRole("tab", { name: new RegExp(name) });
const tileCount = (name) => Number(tile(name).querySelector(".ui-tabs__count").textContent);
// What the list itself holds: its pages' "of n" when it has more than one
// page, else its cards. (No "n Emails" line repeats the tab's count.)
const listTotal = () => {
  const pages = document.querySelector(".mcp-pages span");
  if (pages) return Number(pages.textContent.match(/ of (\d+)/)[1]);
  return document.querySelectorAll(".mcp-list article.mcp-email").length;
};
// By Candidate: the candidate cards on screen (every test here fits one page).
const candidateCards = () => document.querySelectorAll(".mcp-list > .mcp-group--candidate").length;
async function pick(label, value) {
  const select = await screen.findByRole("combobox", { name: label });
  await waitFor(() => expect([...select.options].map((o) => o.value)).toContain(value));
  fireEvent.change(select, { target: { value } });
}
// The Download menu's counts, then each file as the server served it.
async function downloads() {
  const button = screen.getByRole("button", { name: /Download/ });
  await waitFor(() => expect(button).not.toBeDisabled());
  fireEvent.click(button);
  const menu = screen.getByRole("menu", { name: "Download format" });
  const shown = within(menu).getAllByRole("menuitem").map((item) => Number(item.textContent.match(/\((\d+)\)/)[1]));
  const files = [];
  for (const format of ["xlsx", "json"]) {
    if (!screen.queryByRole("menu", { name: "Download format" })) fireEvent.click(button);
    const before = server.downloads.length;
    fireEvent.click(within(screen.getByRole("menu", { name: "Download format" })).getByRole("menuitem", { name: format === "xlsx" ? /Excel/ : /JSON/ }));
    await waitFor(() => expect(server.downloads.length).toBe(before + 1));
    await waitFor(() => expect(button).not.toBeDisabled());
    files.push(server.downloads.at(-1));
  }
  return { shown, files };
}

describe("Hitachi on Selection Related: shown = filtered = downloaded", () => {
  it("All Mails: the counter, the list, the Download menu and both files hold the same 15", async () => {
    renderPage("selection", "mails");
    await pick("Company filter", "hitachi");
    await waitFor(() => expect(tileCount("All Alerts")).toBe(15));
    await waitFor(() => expect(listTotal()).toBe(15));
    const { shown, files } = await downloads();
    expect(shown).toEqual([15, 15]);
    const hitachi = ALERTS.filter((row) => row.company_key === "hitachi" && kindOf(row) === "selection").map((row) => row.id).sort();
    for (const file of files) {
      expect(file.ids.slice().sort()).toEqual(hitachi);
      expect(file.params.get("company_key")).toBe("hitachi");
      expect(file.params.get("view")).toBe("category");
      expect(file.params.get("classification_group")).toBe("selection");
    }
  });

  it("By Candidate: the candidates' cards add up to the counter and the files", async () => {
    renderPage("selection", "candidates");
    await pick("Company filter", "hitachi");
    await waitFor(() => expect(tileCount("All Alerts")).toBe(15));
    await waitFor(() => expect(candidateCards()).toBe(2));
    // Each candidate's count pill: Pooja's 12 and Arun's 3.
    const counted = screen.getAllByLabelText(/^\d+ Selection alerts?$/).map((pill) => Number(pill.getAttribute("aria-label").match(/^\d+/)[0]));
    expect(counted.sort((a, b) => b - a)).toEqual([12, 3]);
    const { shown, files } = await downloads();
    expect(shown).toEqual([15, 15]);
    expect(files.map((file) => file.ids.length)).toEqual([15, 15]);
  });
});

describe("every tile under search, status and company", () => {
  it.each(["selection", "interview"])("%s: each tile's counter is its list, its Download count and its files", async (category) => {
    renderPage(category, "mails");
    const status = category === "selection" ? "offer_received" : "interview_confirmed";
    await pick("Company filter", "hitachi");
    await pick("Status filter", status);
    fireEvent.change(screen.getByRole("textbox", { name: "Search notifications" }), { target: { value: category === "selection" ? "offer" : "invite" } });
    for (const name of ["Unread", "Opened", "AI Retry", "All Alerts"]) {
      fireEvent.click(tile(name));
      const truth = select(new URLSearchParams({ classification_group: category, company_key: "hitachi", classification: status,
        search: category === "selection" ? "offer" : "invite", ...TILES[{ Unread: "unread", Opened: "opened", "AI Retry": "retry", "All Alerts": "all" }[name]] })).length;
      await waitFor(() => expect(tileCount(name)).toBe(truth));
      await waitFor(() => expect(listTotal()).toBe(truth));
      if (!truth) continue;
      const { shown, files } = await downloads();
      expect(shown).toEqual([truth, truth]);
      expect(files.map((file) => file.ids.length)).toEqual([truth, truth]);
    }
  });
});

describe("an open card's history follows the filters", () => {
  it("lists only the mails its count counts, and asks again when the status changes", async () => {
    renderPage("selection", "candidates");
    await pick("Company filter", "hitachi");
    const pooja = await screen.findByRole("article", { name: "Pooja Fakename" });
    fireEvent.click(within(pooja).getByRole("button", { name: /companies and emails for/ }));
    const card = await screen.findByRole("article", { name: "Pooja Fakename, Hitachi" });
    const list = await within(card).findByRole("list", { name: "Emails, newest first" });
    await waitFor(() => expect(within(list).getAllByRole("listitem")).toHaveLength(12));
    await pick("Status filter", "offer_received");
    const offers = ALERTS.filter((row) => row.candidate_id === "c-pooja" && row.company_key === "hitachi" && row.classification === "offer_received");
    await waitFor(() => expect(within(screen.getByRole("article", { name: "Pooja Fakename, Hitachi" })).getAllByRole("listitem")).toHaveLength(offers.length));
    expect(within(screen.getByRole("article", { name: "Pooja Fakename" })).getAllByLabelText(`${offers.length} Selection alerts`)).toHaveLength(1);
    const asked = new URL(server.calls.filter((path) => path.includes("/groups/emails?")).at(-1), "http://test.invalid").searchParams;
    expect(asked.get("classification")).toBe("offer_received");
  });
});

// Reset Filters (owner, 6 Dec 2026): one click puts the search, company, status
// and alert tab back to their defaults; the counters, the list and both files
// follow at once. The reader's view, page and alert sound are settings, not
// filters, and stay.
describe("Reset Filters", () => {
  // The shared Reset (Daily Ops' look) carries its count: "Reset Filters (2 set)".
  const resetButton = () => screen.getByRole("button", { name: /^Reset Filters/ });
  const searchBox = () => screen.getByRole("textbox", { name: "Search notifications" });
  const selection = ALERTS.filter((row) => kindOf(row) === "selection");

  it("All Mails: clears every filter, and the counters, list and both files hold all 71 again", async () => {
    renderPage("selection", "mails");
    await waitFor(() => expect(listTotal()).toBe(71));
    expect(resetButton()).toBeDisabled();
    // The reader's alarm settings, which a reset leaves alone.
    const sound = screen.getByRole("group", { name: "Selection alarm sound" });
    fireEvent.click(within(sound).getByRole("button", { name: "Mute selection alarm" }));
    fireEvent.change(within(sound).getByRole("slider", { name: "Selection alarm volume" }), { target: { value: "40" } });

    await pick("Company filter", "hitachi");
    await pick("Status filter", "offer_received");
    fireEvent.change(searchBox(), { target: { value: "offer" } });
    fireEvent.click(tile("Unread"));
    const narrowed = select(new URLSearchParams({ classification_group: "selection", company_key: "hitachi",
      classification: "offer_received", search: "offer", is_read: "false" })).length;
    await waitFor(() => expect(tileCount("Unread")).toBe(narrowed));
    await waitFor(() => expect(listTotal()).toBe(narrowed));
    expect(resetButton()).toBeEnabled();

    fireEvent.click(resetButton());
    expect(searchBox()).toHaveValue("");
    expect(screen.getByRole("combobox", { name: "Company filter" })).toHaveValue("");
    expect(screen.getByRole("combobox", { name: "Status filter" })).toHaveValue("");
    expect(tile("All Alerts")).toHaveAttribute("aria-selected", "true");
    expect(resetButton()).toBeDisabled();
    await waitFor(() => expect(tileCount("All Alerts")).toBe(71));
    await waitFor(() => expect(tileCount("Unread")).toBe(selection.filter((row) => !row.is_read).length));
    await waitFor(() => expect(listTotal()).toBe(71));
    const { shown, files } = await downloads();
    expect(shown).toEqual([71, 71]);
    for (const file of files) {
      expect(file.ids.slice().sort()).toEqual(selection.map((row) => row.id).sort());
      for (const key of ["company_key", "classification", "search", "is_read", "priority"]) expect(file.params.get(key) || "").toBe("");
    }
    // Still All Mails, still muted at 40%.
    expect(screen.getByRole("tab", { name: /All Mails/ })).toHaveAttribute("aria-selected", "true");
    expect(window.localStorage.getItem("mailAlerts.selection.view")).toBe("mails");
    expect(within(sound).getByRole("button", { name: "Unmute selection alarm" })).toHaveAttribute("aria-pressed", "true");
    expect(within(sound).getByRole("slider", { name: "Selection alarm volume" }).value).toBe("40");
  });

  it("By Candidate: every candidate's card comes back, in the same view", async () => {
    renderPage("selection", "candidates");
    await pick("Company filter", "hitachi");
    await waitFor(() => expect(candidateCards()).toBe(2));
    fireEvent.click(resetButton());
    const everyone = new Set(selection.map((row) => row.candidate_id)).size;
    await waitFor(() => expect(candidateCards()).toBe(everyone));
    await waitFor(() => expect(tileCount("All Alerts")).toBe(71));
    const counted = screen.getAllByLabelText(/^\d+ Selection alerts?$/).map((pill) => Number(pill.getAttribute("aria-label").match(/^\d+/)[0]));
    expect(counted.reduce((sum, n) => sum + n, 0)).toBe(71);
    expect(screen.getByRole("tab", { name: /By Candidate/ })).toHaveAttribute("aria-selected", "true");
    expect(window.localStorage.getItem("mailAlerts.selection.view")).toBe("candidates");
    const { shown, files } = await downloads();
    expect(shown).toEqual([71, 71]);
    expect(files.map((file) => file.ids.length)).toEqual([71, 71]);
  });

  it("is on while any filter is -- a tab alone counts, a blank search does not -- and goes back to page one", async () => {
    renderPage("interview");
    await waitFor(() => expect(listTotal()).toBe(20));
    expect(resetButton()).toBeDisabled();
    fireEvent.change(searchBox(), { target: { value: "   " } });
    expect(resetButton()).toBeDisabled();
    fireEvent.click(tile("Opened"));
    expect(resetButton()).toBeEnabled();
    const opened = ALERTS.filter((row) => kindOf(row) === "interview" && row.is_read).length;
    await screen.findByText(new RegExp(`^1–10 of ${opened} · Opened$`));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText(new RegExp(`^11–${opened} of ${opened} · Opened$`));

    fireEvent.click(resetButton());
    expect(searchBox()).toHaveValue("");
    expect(tile("All Alerts")).toHaveAttribute("aria-selected", "true");
    await screen.findByText("1–10 of 20 · All Alerts");
    expect(resetButton()).toBeDisabled();
    for (const [label, value] of [["Company filter", "hitachi"], ["Status filter", "interview_confirmed"]]) {
      await pick(label, value);
      expect(resetButton()).toBeEnabled();
      fireEvent.click(resetButton());
      expect(screen.getByRole("combobox", { name: label })).toHaveValue("");
      expect(resetButton()).toBeDisabled();
    }
    await waitFor(() => expect(tileCount("All Alerts")).toBe(20));
  });
});

// Between a filter change and its counts, the menu offered the old filters'
// count while the file held the new filters' rows. Production, 6 Dec 2026:
// Reset Filters from Hitachi's 15 left "JSON (15)" on offer for 0.7s, and the
// file held all 63. The Download button waits for the counts now.
describe("the Download menu waits for the counts of the current filters", () => {
  it("is off from a reset until the new counts arrive, then offers what the file holds", async () => {
    renderPage("selection", "mails");
    await pick("Company filter", "hitachi");
    await waitFor(() => expect(tileCount("All Alerts")).toBe(15));
    const button = screen.getByRole("button", { name: /Download/ });
    await waitFor(() => expect(button).not.toBeDisabled());
    fireEvent.click(button);
    expect(screen.getByRole("menu", { name: "Download format" })).toHaveTextContent("JSON (15)");

    let release;
    server.gate = new Promise((resolve) => { release = resolve; });
    fireEvent.click(screen.getByRole("button", { name: /^Reset Filters/ }));
    // The counts are still Hitachi's: nothing may be downloaded under them.
    await waitFor(() => expect(button).toBeDisabled());
    expect(tileCount("All Alerts")).toBe(15);
    expect(screen.queryByRole("menu", { name: "Download format" })).toBeNull();

    server.gate = null;
    release();
    await waitFor(() => expect(tileCount("All Alerts")).toBe(71));
    const { shown, files } = await downloads();
    expect(shown).toEqual([71, 71]);
    expect(files.map((file) => file.ids.length)).toEqual([71, 71]);
  });
});

// Phones under 768px (13 Dec 2026 mobile trim): the search is the header's,
// Refresh and Filters sit in the list's title bar, company, status, sort and
// the alarm volume in a sheet, Download and the sound in the ⋮ menu. Every
// filter still reaches the counters, the list and the files.
describe("on a phone", () => {
  const width = (px) => vi.stubGlobal("matchMedia", (query) => {
    const max = query.match(/max-width:\s*(\d+)px/);
    return { matches: Boolean(max) && px <= Number(max[1]), media: query, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} };
  });
  let shell;
  function ShellProbe() { shell = useMobilePageState(); return null; }
  const renderPhone = (category, view) => {
    if (view) window.localStorage.setItem("mailAlerts.selection.view", view);
    return render(<ConfirmProvider><MobilePageProvider><MailCategoryPage category={category} /><ShellProbe /></MobilePageProvider></ConfirmProvider>);
  };
  const menuItems = async () => {
    fireEvent.click(screen.getByRole("button", { name: "Download and sound" }));
    return within(screen.getByRole("menu", { name: "Download and sound" }));
  };

  it("Selection: filters in the sheet reach the counters, the list and both files from the ⋮ menu", async () => {
    width(390);
    renderPhone("selection", "mails");
    // The list's bar holds the All Mails / By Candidate switch and the actions;
    // no "Selection Alerts (n)" title or "Updated" time (owner, 16 Dec 2026).
    const bar = document.querySelector(".m-section-bar");
    expect(within(bar).getByRole("tablist", { name: "Show alerts" })).toBeTruthy();
    expect(within(bar).getByRole("button", { name: /^(Refresh|Updating)$/ })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: /Selection Alerts/ })).toBeNull();
    expect(bar.textContent).not.toMatch(/Updated/);
    // No second search box on the page: the header's icon holds it.
    expect(screen.queryByRole("textbox", { name: "Search notifications" })).toBeNull();
    await waitFor(() => expect(shell.search).toMatchObject({ label: "Search notifications", placeholder: "Search mail alerts..." }));
    fireEvent.click(screen.getByRole("button", { name: "Filters and sort" }));
    const sheet = within(screen.getByRole("dialog", { name: "Filters and sort" }));
    expect(sheet.getByRole("combobox", { name: "Status filter" })).toBeTruthy();
    expect(sheet.getByRole("combobox", { name: "Sort" })).toBeTruthy();
    expect(sheet.getByRole("slider", { name: "Selection alarm volume" })).toBeTruthy();
    await pick("Company filter", "hitachi");
    await waitFor(() => expect(tileCount("All Alerts")).toBe(15));
    fireEvent.click(sheet.getByRole("button", { name: /^Apply/ }));
    expect(screen.queryByRole("dialog", { name: "Filters and sort" })).toBeNull();
    expect(screen.getByRole("button", { name: "Filters and sort, 1 in use" })).toBeTruthy();
    await waitFor(() => expect(listTotal()).toBe(15));

    let menu = await menuItems();
    const excel = menu.getByRole("menuitem", { name: "Download Excel (15)" });
    await waitFor(() => expect(excel).not.toBeDisabled());
    expect(menu.getByRole("menuitem", { name: "Download JSON (15)" })).toBeTruthy();
    expect(menu.getByRole("menuitemcheckbox", { name: "Mute selection alarm" })).toBeTruthy();
    expect(menu.getByRole("menuitem", { name: "Test alarm" })).toBeTruthy();
    fireEvent.click(excel);
    await waitFor(() => expect(server.downloads).toHaveLength(1));
    const hitachi = ALERTS.filter((row) => row.company_key === "hitachi" && kindOf(row) === "selection").map((row) => row.id).sort();
    expect(server.downloads[0].ids.slice().sort()).toEqual(hitachi);
    expect(server.downloads[0].params.get("format")).toBe("xlsx");
    expect(server.downloads[0].params.get("company_key")).toBe("hitachi");

    // The header's search narrows the same list.
    act(() => shell.search.onChange("Offer letter"));
    await waitFor(() => expect(server.calls.some((call) => call.includes("search=Offer"))).toBe(true));
    menu = await menuItems();
    await waitFor(() => expect(menu.getByRole("menuitem", { name: /Download JSON/ })).not.toBeDisabled());
  });

  it("Interview: the bell's mute and test are in the ⋮ menu, and the sheet has no alarm volume", async () => {
    width(375);
    renderPhone("interview");
    await waitFor(() => expect(tileCount("All Alerts")).toBe(20));
    const menu = await menuItems();
    const mute = menu.getByRole("menuitemcheckbox", { name: "Mute interview bell" });
    expect(mute).toHaveAttribute("aria-checked", "false");
    expect(menu.getByRole("menuitem", { name: "Test interview bell" })).toBeTruthy();
    fireEvent.click(mute);
    fireEvent.click(screen.getByRole("button", { name: "Download and sound" }));
    expect(screen.getByRole("menuitemcheckbox", { name: "Mute interview bell" })).toHaveAttribute("aria-checked", "true");
    fireEvent.click(screen.getByRole("menuitemcheckbox", { name: "Mute interview bell" }));
    fireEvent.click(screen.getByRole("button", { name: "Filters and sort" }));
    expect(within(screen.getByRole("dialog", { name: "Filters and sort" })).queryByRole("slider")).toBeNull();
  });

  it("a counter chip still filters the list", async () => {
    width(320);
    renderPhone("selection", "mails");
    await waitFor(() => expect(tileCount("All Alerts")).toBe(71));
    fireEvent.click(tile("Unread"));
    await waitFor(() => expect(server.calls.some((call) => call.includes("/emails?") && call.includes("is_read=false"))).toBe(true));
    expect(tile("Unread")).toHaveAttribute("aria-selected", "true");
  });

  it("tablets and laptops keep the page's own search, filters, Refresh, Download and sound", async () => {
    width(768);
    renderPhone("selection", "mails");
    expect(screen.getByRole("textbox", { name: "Search notifications" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /Download/ })).toBeTruthy();
    expect(screen.getByRole("group", { name: "Selection alarm sound" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Filters and sort" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Download and sound" })).toBeNull();
  });
});
