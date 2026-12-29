// Selection Related (owner, 24 Nov): each candidate once, in an expandable card
// with their total alerts, company count and latest status; every company and
// its emails sit inside it. Names are invented.
import React from "react";
import { afterEach, describe, expect, it, vi, beforeEach } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { ConfirmProvider } from "../context/ConfirmContext.jsx";
import { captureLayout } from "../test/captureLayout.js";
import { MailCategoryPage, groupsByCandidate } from "./MailCategoryPage.jsx";

// These cases cover the By Candidate view; All Mails is the default since 29 Nov.
beforeEach(() => window.localStorage.setItem("mailAlerts.selection.view", "candidates"));

// The server's split (recruitment_mail_store INTERVIEW_RELATED_CLASSIFICATIONS),
// written out here rather than taken from the screen's own copy.
const INTERVIEW_KINDS = new Set(["interview_shortlisted", "interview_confirmed", "interview_rescheduled", "interview_cancelled",
  "interview_needs_reading", "post_interview_shortlisted", "final_round_cleared"]);
const kindOf = (row) => (row.classification === "recruitment_walkin" ? "" : INTERVIEW_KINDS.has(row.classification) ? "interview" : "selection");

const g = (over) => ({
  candidate_id: "c-asha", candidate_name: "Asha Fakename", candidate_email: "asha@example.com",
  total: 2, unread: 1, read: 1, category_total: 2, category_unread: 1, category_read: 1,
  latest_classification: "offer_received", latest_status: "Offer Received", latest_status_evidence: "stated", ...over,
});
// As the server returns them with group_by=candidate: Asha's three companies
// (newest first), then Ravi's one.
const GROUPS = [
  g({ company_key: "infosys", company_name: "Infosys", latest_at: "2026-11-20T10:00:00Z",
      latest_classification: "joining_confirmed", latest_status: "Joining Confirmed" }),
  g({ company_key: "tcs", company_name: "TCS", latest_at: "2026-11-18T10:00:00Z", category_total: 3, category_unread: 0, category_read: 3 }),
  g({ company_key: "wipro", company_name: "Wipro", latest_at: "2026-11-02T10:00:00Z", category_total: 1, category_unread: 1, category_read: 0 }),
  g({ candidate_id: "c-ravi", candidate_name: "Ravi Testcase", candidate_email: "ravi@example.com", company_key: "hcltech",
      company_name: "HCLTech", latest_at: "2026-11-10T10:00:00Z", category_total: 1, category_unread: 0, category_read: 1 }),
];

function serve(groups = GROUPS) {
  const calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url) => {
    calls.push(String(url));
    const body = String(url).includes("/groups/emails?")
      ? { notifications: [{ id: `m-${calls.length}`, candidate_id: "c", classification: "offer_received", candidate_status: "Offer Received",
          email_subject: "Offer letter", is_read: true, email_received_at: "2026-11-14T08:00:00Z" }], total: 1 }
      : String(url).includes("/groups?") ? { groups, total: 2, companies: [] }
      : { notifications: [], total: 0, summary: {} };
    return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  return calls;
}
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("one card per candidate", () => {
  it("gathers a candidate's companies, sums their alerts and takes the newest company's status", () => {
    const [asha, ravi] = groupsByCandidate(GROUPS);
    expect(asha.groups.map((x) => x.company_name)).toEqual(["Infosys", "TCS", "Wipro"]);
    expect([asha.total, asha.unread, asha.opened]).toEqual([6, 2, 4]);
    expect(asha.latest.latest_status).toBe("Joining Confirmed");
    expect(ravi.groups).toHaveLength(1);
  });

  it("shows each candidate once with total alerts, company count and latest status", async () => {
    serve();
    render(<ConfirmProvider><MailCategoryPage category="selection" /></ConfirmProvider>);
    const asha = await screen.findByRole("article", { name: "Asha Fakename" });
    expect(screen.getAllByRole("article", { name: "Asha Fakename" })).toHaveLength(1);
    expect(within(asha).getByLabelText("6 Selection alerts")).toBeInTheDocument();
    expect(asha.querySelector(".mcp-pill--companies").textContent).toBe("3 employment processes");
    expect(asha.querySelector(".mcp-pill--new").textContent).toBe("2 unread");
    expect(asha.querySelector(".mcp-pill--status").textContent).toBe("Joining Confirmed");
    // Each figure once: the count says what it counts, and opened is not repeated.
    expect(within(asha).getByLabelText("6 Selection alerts").textContent).toBe("6 alerts");
    expect(asha.querySelector(".mcp-group__opened")).toBeNull();
    const badges = asha.querySelector(".mcp-group__badges");
    expect(badges.parentElement.className).toContain("mcp-group__head");
    expect([...badges.children].map((b) => b.className.match(/mcp-pill--(\w+)/)[1])).toEqual(["count", "companies", "new", "status"]);
    expect(screen.getByRole("article", { name: "Ravi Testcase" }).querySelector(".mcp-pill--companies").textContent).toBe("1 employment process");
    expect(document.querySelectorAll(".mcp-list > .mcp-group--candidate")).toHaveLength(2);
    expect(screen.queryByText(/^\d+ Candidates?$/)).toBeNull();
    // Folded: no company card until it is opened.
    expect(screen.queryByRole("article", { name: "Asha Fakename, Infosys" })).toBeNull();
  });

  it("opens to every company, folded, each opening to its own emails", async () => {
    const calls = serve();
    render(<ConfirmProvider><MailCategoryPage category="selection" /></ConfirmProvider>);
    const asha = await screen.findByRole("article", { name: "Asha Fakename" });
    fireEvent.click(within(asha).getByRole("button", { name: "Show companies and emails for Asha Fakename" }));
    const companies = within(asha).getByRole("group", { name: "Asha Fakename's companies" });
    expect(within(companies).getAllByRole("article").map((a) => a.getAttribute("aria-label")))
      .toEqual(["Asha Fakename, Infosys", "Asha Fakename, TCS", "Asha Fakename, Wipro"]);
    const tcs = within(companies).getByRole("article", { name: "Asha Fakename, TCS" });
    expect(tcs.querySelector(".mcp-group__name").textContent).toBe("TCS");
    expect(within(tcs).getByLabelText("3 Selection emails")).toBeInTheDocument();
    expect(calls.some((url) => url.includes("/groups/emails?"))).toBe(false);
    fireEvent.click(within(tcs).getByRole("button", { name: "Show emails for Asha Fakename at TCS" }));
    await waitFor(() => expect(within(tcs).getAllByRole("listitem")).toHaveLength(1));
    expect(calls.find((url) => url.includes("/groups/emails?"))).toContain("company_key=tcs");
  });

  it("a single company opens straight to its emails", async () => {
    serve();
    render(<ConfirmProvider><MailCategoryPage category="selection" /></ConfirmProvider>);
    const ravi = await screen.findByRole("article", { name: "Ravi Testcase" });
    fireEvent.click(within(ravi).getByRole("button", { name: "Show companies and emails for Ravi Testcase" }));
    expect(await within(ravi).findByRole("list", { name: "Emails, newest first" })).toBeInTheDocument();
  });
});

// Each count once (6 Dec 2026): a candidate with one visible company showed
// "15 alerts, 7 unread" on their card and "15 emails, 7 unread" again on the
// company's card under it. With one visible company the counts are on the
// candidate's card only; with several, each company keeps its own.
describe("each count once", () => {
  // Kavya: Northwind with 15 Selection alerts (7 unread) -- the store also
  // holds 1 Interview mail with Northwind, which this page never shows; Contoso
  // with 1 opened alert. Invented names.
  const kavya = (over) => g({ candidate_id: "c-kavya", candidate_name: "Kavya Fakename", candidate_email: "kavya@example.com", ...over });
  const NORTHWIND = kavya({ company_key: "northwind", company_name: "Northwind", latest_at: "2026-12-04T10:00:00Z",
    total: 15, unread: 7, read: 8, category_total: 15, category_unread: 7, category_read: 8,
    latest_classification: "joining_confirmed", latest_status: "Joining Confirmed" });
  const CONTOSO = kavya({ company_key: "contoso", company_name: "Contoso", latest_at: "2026-11-02T10:00:00Z",
    total: 1, unread: 0, read: 1, category_total: 1, category_unread: 0, category_read: 1 });
  const mail = (i, over) => ({ id: `n-${i}`, candidate_id: "c-kavya", classification: "joining_confirmed", candidate_status: "Joining Confirmed",
    email_subject: `Onboarding step ${i}`, is_read: i >= 7, email_received_at: `2026-12-04T${String(10 - (i % 10)).padStart(2, "0")}:00:00Z`, ...over });
  const HISTORY = {
    northwind: [...Array.from({ length: 15 }, (_, i) => mail(i)), mail(15, { classification: "interview_confirmed", candidate_status: "Interview Confirmed", is_read: true })],
    contoso: [mail(20, { classification: "offer_received", candidate_status: "Offer Received", is_read: true })],
  };
  // As the server does: a group is listed when any of its alerts matches the
  // page's filters, and its counts are its whole history in the page's
  // category, which is what its history lists (recruitment_mail_store
  // list_notification_groups, list_group_emails).
  function serveFiltered(groups = [NORTHWIND, CONTOSO]) {
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      const params = new URL(String(url), "http://test.invalid").searchParams;
      let body;
      if (String(url).includes("/groups/emails?")) {
        const rows = (HISTORY[params.get("company_key")] || []).filter((row) => kindOf(row) === params.get("classification_group"));
        body = { notifications: rows, total: rows.length };
      } else if (String(url).includes("/groups?")) {
        const search = (params.get("search") || "").toLowerCase();
        const shown = groups.filter((x) => (!params.get("company_key") || x.company_key === params.get("company_key"))
          && (!search || `${x.candidate_name} ${x.company_name}`.toLowerCase().includes(search))
          && (params.get("is_read") !== "false" || x.category_unread > 0));
        body = { groups: shown, total: new Set(shown.map((x) => x.candidate_id)).size,
          companies: [{ key: "contoso", name: "Contoso" }, { key: "northwind", name: "Northwind" }] };
      } else body = { notifications: [], total: 0, summary: {} };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
  }
  const page = () => render(<ConfirmProvider><MailCategoryPage category="selection" /></ConfirmProvider>);
  const card = () => screen.findByRole("article", { name: "Kavya Fakename" });
  const figures = (article) => [...article.querySelectorAll(".mcp-pill--count, .mcp-pill--companies, .mcp-pill--new")].map((p) => p.textContent);
  const openCandidate = (article) => fireEvent.click(within(article).getByRole("button", { name: "Show companies and emails for Kavya Fakename" }));

  it("one visible company: total and unread on the candidate's card only, nothing repeated under it", async () => {
    serveFiltered();
    page();
    expect(figures(await card())).toEqual(["16 alerts", "2 employment processes", "7 unread"]);
    fireEvent.change(screen.getByLabelText("Company filter"), { target: { value: "northwind" } });
    await waitFor(async () => expect(figures(await card())).toEqual(["15 alerts", "1 employment process", "7 unread"]));
    const kavyaCard = await card();
    openCandidate(kavyaCard);
    const northwind = await screen.findByRole("article", { name: "Kavya Fakename, Northwind" });
    await waitFor(() => expect(within(northwind).getAllByRole("listitem")).toHaveLength(15));
    // The company card is its name and its emails: no counts, no unread, no status.
    expect(northwind.querySelector(".mcp-group__badges")).toBeNull();
    expect(northwind.querySelector(".mcp-pill")).toBeNull();
    expect(northwind.className).toContain("mcp-group--alone");
    // Its history is the 15 the candidate's card counts: no line counting the
    // Interview mail beside them, which this page does not list (6 Dec 2026).
    expect(northwind.querySelector(".mcp-history__summary")).toBeNull();
    expect(northwind.textContent).not.toMatch(/Interview|All emails with/);
    expect(within(northwind).getByRole("button", { name: "Mark all as read" })).toBeInTheDocument();
    // Each figure appears once in the whole candidate card.
    expect(kavyaCard.textContent.match(/7 unread/g)).toHaveLength(1);
    expect(kavyaCard.textContent.match(/15 (alerts|emails)/g)).toHaveLength(1);
    expect(kavyaCard.querySelectorAll(".mcp-pill--status")).toHaveLength(1);
    captureLayout("mail-category-one-company", document.querySelector(".mcp"));
  });

  it("several visible companies: the candidate's totals and each company's own counts", async () => {
    serveFiltered();
    page();
    const kavyaCard = await card();
    expect(figures(kavyaCard)).toEqual(["16 alerts", "2 employment processes", "7 unread"]);
    openCandidate(kavyaCard);
    const northwind = await screen.findByRole("article", { name: "Kavya Fakename, Northwind" });
    const contoso = screen.getByRole("article", { name: "Kavya Fakename, Contoso" });
    expect(figures(northwind)).toEqual(["15 emails", "7 unread"]);
    expect(figures(contoso)).toEqual(["1 email"]);
    expect(contoso.querySelector(".mcp-pill--status").textContent).toBe("Offer Received");
    expect(northwind.className).not.toContain("mcp-group--alone");
    captureLayout("mail-category-two-companies", document.querySelector(".mcp"));
  });

  it("the counts and the one-company view follow the search and the tabs", async () => {
    serveFiltered();
    page();
    expect(figures(await card())).toEqual(["16 alerts", "2 employment processes", "7 unread"]);
    // Search narrows Kavya to Contoso: its counts become hers, shown once.
    fireEvent.change(screen.getByLabelText("Search notifications"), { target: { value: "contoso" } });
    await waitFor(async () => expect(figures(await card())).toEqual(["1 alert", "1 employment process"]));
    openCandidate(await card());
    const contoso = await screen.findByRole("article", { name: "Kavya Fakename, Contoso" });
    await waitFor(() => expect(within(contoso).getAllByRole("listitem")).toHaveLength(1));
    expect(contoso.querySelector(".mcp-pill")).toBeNull();
    // Nothing unread and nothing the card does not already say: no history line.
    expect(contoso.querySelector(".mcp-history__head")).toBeNull();
    // Unread narrows her to Northwind.
    fireEvent.change(screen.getByLabelText("Search notifications"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("tab", { name: /^Unread/ }));
    await waitFor(async () => expect(figures(await card())).toEqual(["15 alerts", "1 employment process", "7 unread"]));
  });

  it("still opens and closes: the candidate, and the company's emails inside it", async () => {
    serveFiltered([NORTHWIND]);
    page();
    const kavyaCard = await card();
    openCandidate(kavyaCard);
    const northwind = await screen.findByRole("article", { name: "Kavya Fakename, Northwind" });
    expect(await within(northwind).findByRole("list", { name: "Emails, newest first" })).toBeInTheDocument();
    fireEvent.click(within(northwind).getByRole("button", { name: "Hide emails for Kavya Fakename at Northwind" }));
    expect(within(northwind).queryByRole("list", { name: "Emails, newest first" })).toBeNull();
    fireEvent.click(within(northwind).getByRole("button", { name: "Show emails for Kavya Fakename at Northwind" }));
    expect(await within(northwind).findByRole("list", { name: "Emails, newest first" })).toBeInTheDocument();
    fireEvent.click(within(kavyaCard).getByRole("button", { name: "Hide companies and emails for Kavya Fakename" }));
    expect(screen.queryByRole("article", { name: "Kavya Fakename, Northwind" })).toBeNull();
  });
});

// P0, 6 Dec 2026: Selection Related -> By Candidate -> a candidate -> "Company
// not identified" listed 15 emails, 1 Selection and 14 Interview. Each page
// lists its own category only, whatever the server sends. Invented names.
describe("one category per page", () => {
  const pooja = { candidate_id: "c-pooja", candidate_name: "Pooja Fakename", candidate_email: "pooja@example.com" };
  const row = (id, classification, over = {}) => ({ id, ...pooja, classification, candidate_status: "", company_name: null,
    email_subject: `Mail ${id}`, is_read: true, email_received_at: `2026-12-0${1 + (Number(id.replace(/\D/g, "")) % 5)}T08:00:00Z`, ...over });
  // What the store holds for Pooja with no company: one Selection mail (a
  // joining-date request) and fourteen interviews with as many employers.
  const STORED = [
    row("s1", "selection_needs_reading", { email_subject: "Fwd: Change joining date at Contoso" }),
    ...Array.from({ length: 14 }, (_, i) => row(`i${i}`, ["interview_confirmed", "interview_needs_reading", "interview_cancelled"][i % 3],
      { email_subject: `Interview round ${i} with employer ${i}`, is_read: i % 4 !== 0 })),
  ];
  const FABRIKAM = [row("f1", "offer_received", { company_name: "Fabrikam", is_read: false }), row("f2", "joining_confirmed", { company_name: "Fabrikam" }),
    row("f3", "interview_confirmed", { company_name: "Fabrikam", is_read: false })];
  const groupOf = (key, name, rows, over = {}) => {
    const own = rows.filter((r) => kindOf(r) === "selection");
    const unread = own.filter((r) => !r.is_read).length;
    return { ...pooja, company_key: key, company_name: name, total: own.length, unread, read: own.length - unread,
      category_total: own.length, category_unread: unread, category_read: own.length - unread,
      latest_classification: own[0]?.classification, latest_status: "", latest_subject: own[0]?.email_subject,
      latest_at: own[0]?.email_received_at, ...over };
  };
  const HISTORIES = { "~c0nversat10n001": STORED, fabrikam: FABRIKAM };
  const SELECTION_GROUPS = [groupOf("fabrikam", "Fabrikam", FABRIKAM), groupOf("~c0nversat10n001", null, STORED)];

  // `stale`: the history and the per-email list ignore the category, as the
  // server before 6 Dec 2026 did.
  function serveStore({ groups = SELECTION_GROUPS, histories = HISTORIES, emails = [], stale = false } = {}) {
    const calls = [];
    vi.stubGlobal("fetch", vi.fn(async (url, options = {}) => {
      calls.push({ url: String(url), method: options.method || "GET" });
      const params = new URL(String(url), "http://test.invalid").searchParams;
      const mine = (rows) => rows.filter((r) => stale || kindOf(r) === params.get("classification_group"));
      const body = String(url).includes("/groups/emails?") ? (() => { const rows = mine(histories[params.get("company_key")] || []); return { notifications: rows, total: rows.length }; })()
        : String(url).includes("/groups?") ? { groups, total: new Set(groups.map((x) => x.candidate_id)).size, companies: [] }
        : String(url).includes("/mail-monitoring/emails?") ? { emails: mine(emails), total: mine(emails).length, companies: [] }
        : { notifications: [], total: 0, summary: {}, status: "ok" };
      return new Response(JSON.stringify(body), { status: 200, headers: { "Content-Type": "application/json" } });
    }));
    return calls;
  }
  const page = (category = "selection") => render(<ConfirmProvider><MailCategoryPage category={category} /></ConfirmProvider>);
  async function openCard(candidateName, label) {
    const candidate = await screen.findByRole("article", { name: candidateName });
    const open = within(candidate).getByRole("button", { name: /companies and emails for/ });
    if (open.getAttribute("aria-expanded") !== "true") fireEvent.click(open);
    const card = (await screen.findAllByRole("article", { name: `${candidateName}, ${label}` }))[0];
    const show = within(card).getByRole("button", { name: /(Show|Hide) emails for/ });
    if (show.getAttribute("aria-expanded") !== "true") fireEvent.click(show);
    return card;
  }
  const listed = (card) => within(card).queryAllByRole("listitem").filter((li) => li.querySelector(".mcp-mail__subject"));

  for (const stale of [false, true]) {
    it(`the reproduction: "Company not identified" lists the 1 Selection email, not the 14 Interview ones${stale ? " (stale server)" : ""}`, async () => {
      const calls = serveStore({ stale });
      page();
      const card = await openCard("Pooja Fakename", "Company not identified");
      await waitFor(() => expect(listed(card)).toHaveLength(1));
      expect(listed(card)[0].querySelector(".mcp-mail__subject").textContent).toBe("Fwd: Change joining date at Contoso");
      expect(within(card).getByLabelText("1 Selection email").textContent).toBe("1 email");
      expect(card.textContent).not.toMatch(/Interview|All emails with/);
      const asked = calls.filter((c) => c.url.includes("/groups/emails?")).map((c) => new URL(c.url, "http://test.invalid").searchParams);
      expect(asked.every((p) => p.get("classification_group") === "selection")).toBe(true);
      const fabrikam = await openCard("Pooja Fakename", "Fabrikam");
      await waitFor(() => expect(listed(fabrikam)).toHaveLength(2));
      expect(fabrikam.textContent).not.toMatch(/Interview/);
      // Mark all as read: the Selection offer only, never the unread interview.
      fireEvent.click(within(fabrikam).getByRole("button", { name: "Mark all as read" }));
      await waitFor(() => expect(calls.filter((c) => c.method === "POST").map((c) => c.url.split("/").at(-2))).toEqual(["f1"]));
      captureLayout(`mail-category-isolated${stale ? "-stale" : ""}`, document.querySelector(".mcp"));
    });
  }

  it("every candidate's every card lists its own category only, as many as it counts", async () => {
    // A seeded mix: 12 candidates, up to 3 companies and no-company
    // conversations each, Selection, Interview and walk-in rows interleaved.
    let seed = 7;  // Park-Miller: exact in doubles
    const rand = (n) => { seed = (seed * 16807) % 2147483647; return seed % n; };
    const kinds = ["offer_received", "joining_confirmed", "selection_needs_reading", "interview_confirmed",
      "interview_needs_reading", "post_interview_shortlisted", "recruitment_walkin", "background_verification"];
    const groups = []; const histories = {};
    for (let c = 0; c < 12; c += 1) {
      const who = { candidate_id: `c-${c}`, candidate_name: `Candidate ${c} Fakename`, candidate_email: `c${c}@example.com` };
      for (let k = 0; k < 1 + rand(3); k += 1) {
        const named = rand(3) > 0;
        const key = named ? `employer ${c}-${k}` : `~conv${c}${k}`;
        const rows = Array.from({ length: 2 + rand(6) }, (_, i) => ({ id: `${c}-${k}-${i}`, ...who, company_name: named ? `Employer ${c}-${k}` : null,
          classification: kinds[rand(kinds.length)], email_subject: `Mail ${c}-${k}-${i}`, is_read: rand(2) === 0,
          email_received_at: `2026-11-${String(10 + rand(18)).padStart(2, "0")}T08:00:00Z` }));
        rows[0].classification = "offer_received";  // every group has Selection mail, as the server lists it
        histories[key] = rows;
        const own = rows.filter((r) => kindOf(r) === "selection");
        const unread = own.filter((r) => !r.is_read).length;
        groups.push({ ...who, company_key: key, company_name: named ? `Employer ${c}-${k}` : null, total: own.length, unread,
          read: own.length - unread, category_total: own.length, category_unread: unread, category_read: own.length - unread,
          latest_classification: "offer_received", latest_status: "Offer Received", latest_subject: rows[0].email_subject,
          latest_at: `2026-11-${String(28 - c).padStart(2, "0")}T08:00:00Z` });
      }
    }
    // The mix holds what the page must leave out.
    const stored = Object.values(histories).flat();
    expect(stored.filter((r) => kindOf(r) === "interview").length).toBeGreaterThan(10);
    expect(stored.some((r) => r.classification === "recruitment_walkin")).toBe(true);
    serveStore({ groups, histories, stale: true });
    page();
    let checked = 0;
    for (let c = 0; c < 12; c += 1) {
      const candidate = await screen.findByRole("article", { name: `Candidate ${c} Fakename` });
      fireEvent.click(within(candidate).getByRole("button", { name: /companies and emails for/ }));
      for (const group of groups.filter((x) => x.candidate_id === `c-${c}`)) {
        // Each card by its own history list, as the chevron names it.
        const id = `mcp-history-${`${group.candidate_id}::${group.company_key}`.replace(/[^a-zA-Z0-9_-]/g, "-")}`;
        const chevron = await waitFor(() => { const el = candidate.querySelector(`[aria-controls="${id}"]`); expect(el).not.toBeNull(); return el; });
        const card = chevron.closest("article");
        if (chevron.getAttribute("aria-expanded") !== "true") fireEvent.click(chevron);
        await waitFor(() => expect(listed(card)).toHaveLength(group.category_total));
        const labels = listed(card).map((li) => li.querySelector(".mcp-mail__label").textContent);
        expect(labels.every((label) => label.startsWith("Selection"))).toBe(true);
        checked += 1;
      }
    }
    expect(checked).toBe(groups.length);
  });

  it("Interview Related lists Interview mail only, even from a response holding Selection mail", async () => {
    serveStore({ emails: [...STORED, ...FABRIKAM], stale: true });
    page("interview");
    await waitFor(() => expect(screen.getAllByRole("article").length).toBe(15));
    const cards = screen.getAllByRole("article");
    expect(cards.some((a) => a.textContent.includes("Change joining date"))).toBe(false);
    expect(cards.some((a) => a.textContent.includes("Fabrikam") && a.textContent.includes("Offer"))).toBe(false);
  });

  it("no-company conversations are separate cards, named by their subject, one company in the count", async () => {
    const other = [row("s9", "background_verification", { email_subject: "Invitation - Digital Employment BGV" }),
      row("s8", "background_verification", { email_subject: "Reminder: Invitation - Digital Employment BGV" })];
    serveStore({
      groups: [groupOf("fabrikam", "Fabrikam", FABRIKAM), groupOf("~c0nversat10n001", null, STORED), groupOf("~c0nversat10n002", null, other)],
      histories: { ...HISTORIES, "~c0nversat10n002": other },
    });
    page();
    const pooja = await screen.findByRole("article", { name: "Pooja Fakename" });
    expect(pooja.querySelector(".mcp-pill--companies").textContent).toBe("2 employment processes");
    fireEvent.click(within(pooja).getByRole("button", { name: /companies and emails for/ }));
    const cards = await screen.findAllByRole("article", { name: "Pooja Fakename, Company not identified" });
    expect(cards.map((card) => card.querySelector(".mcp-group__meta").textContent))
      .toEqual(["Fwd: Change joining date at Contoso", "Invitation - Digital Employment BGV"]);
    fireEvent.click(within(cards[1]).getByRole("button", { name: /Show emails for/ }));
    await waitFor(() => expect(listed(cards[1])).toHaveLength(2));
    captureLayout("mail-category-conversations", document.querySelector(".mcp"));
  });
});

describe("live Selection page (24 Nov)", () => {
  it("never leaves the list dimmed when a live update overtakes the first load", async () => {
    const { readFileSync } = await import("node:fs");
    const { dirname, join } = await import("node:path");
    const { fileURLToPath } = await import("node:url");
    const here = dirname(fileURLToPath(import.meta.url));
    const page = readFileSync(join(here, "MailCategoryPage.jsx"), "utf-8");
    expect(page).toContain("if (current === version.current) setLoading(false);");
    expect(page).not.toContain("if (!silent && current === version.current) setLoading(false);");
    const css = readFileSync(join(here, "MailCategoryPage.css"), "utf-8").replace(/\r\n/g, "\n");
    // On a phone an email subject has the whole row; state and time sit under it.
    expect(css).toContain('.mcp--selection .mcp-mail__row { grid-template-columns: auto minmax(0, 1fr) auto; grid-template-areas: "icon text text" "icon state when";');
  });
});

// Employment processes (7 Dec 2026): the server groups a payroll employer, its
// client and the mail with no company into one process; the candidate's card
// counts processes, the process card names each company's role and the stated
// joining date, and a namesake no mail ties to it is shown apart, unverified,
// with a way to AI Mail Review. The owner's case, with invented names.
describe("one card per employment process", () => {
  const job = {
    key: "northwind professional services", merged: true, name: "Northwind Professional Services",
    label: "Payroll employer: Northwind Professional Services · Client: CCS", joining_date: "2026-11-17",
    evidence: ["A CCS mail states Northwind Professional Services is the payroll employer."],
    members: [
      { key: "northwind professional services", name: "Northwind Professional Services", role: "Payroll employer", total: 7 },
      { key: "ccs", name: "CCS", role: "Client", total: 1 },
      { key: "~joining formalities", name: "", role: "Company not identified", total: 1 },
    ],
    association: null,
  };
  const loose = {
    key: "contoso electronics", merged: false, name: "Contoso Electronics", label: "Contoso Electronics", joining_date: "",
    evidence: [], members: [{ key: "contoso electronics", name: "Contoso Electronics", role: "Employer", total: 1 }],
    association: { process_key: job.key, name: job.name, label: job.label,
      evidence: ["A Northwind Professional Services mail mentions Contoso Electronics without stating how they are related."] },
  };
  const RAVI = { candidate_id: "c-ravi", candidate_name: "Ravi Testcase", candidate_email: "ravi@example.com" };
  const PROCESS_GROUPS = [
    g({ ...RAVI, company_key: "contoso electronics", company_name: "Contoso Electronics", latest_at: "2026-11-20T10:00:00Z",
        category_total: 1, category_unread: 1, category_read: 0, process: loose }),
    g({ ...RAVI, company_key: job.key, company_name: job.name, latest_at: "2026-11-18T10:00:00Z",
        category_total: 9, category_unread: 0, category_read: 9, latest_status: "Joining Confirmed", process: job }),
  ];

  it("counts one employment process and one unverified association, not four companies", async () => {
    serve(PROCESS_GROUPS);
    render(<ConfirmProvider><MailCategoryPage category="selection" /></ConfirmProvider>);
    const ravi = await screen.findByRole("article", { name: "Ravi Testcase" });
    expect(within(ravi).getByLabelText("10 Selection alerts")).toBeInTheDocument();
    expect(ravi.querySelector(".mcp-pill--companies").textContent).toBe("1 employment process");
    expect(ravi.querySelector(".mcp-pill--unverified").textContent).toBe("1 unverified");
  });

  it("names the payroll employer, the client and the joining date, and keeps the namesake apart and unmerged", async () => {
    serve(PROCESS_GROUPS);
    render(<ConfirmProvider><MailCategoryPage category="selection" /></ConfirmProvider>);
    const ravi = await screen.findByRole("article", { name: "Ravi Testcase" });
    fireEvent.click(within(ravi).getByRole("button", { name: "Show companies and emails for Ravi Testcase" }));
    const companies = within(ravi).getByRole("group", { name: "Ravi Testcase's companies" });
    // The process first, the association after it, whatever order the mail arrived in.
    expect(within(companies).getAllByRole("article").map((a) => a.getAttribute("aria-label")))
      .toEqual(["Ravi Testcase, Northwind Professional Services", "Ravi Testcase, Contoso Electronics"]);
    const process = within(companies).getByRole("article", { name: "Ravi Testcase, Northwind Professional Services" });
    expect(within(process).getByLabelText("9 Selection emails")).toBeInTheDocument();
    const line = within(process).getByLabelText("Employment process");
    expect([...line.querySelectorAll(".mcp-process__member")].map((m) => m.textContent))
      .toEqual(["Payroll employer Northwind Professional Services", "Client CCS", "Company not identified · 1 email"]);
    expect(line.querySelector(".mcp-process__date").textContent).toBe("Joining 17 November 2026");
    const namesake = within(companies).getByRole("article", { name: "Ravi Testcase, Contoso Electronics" });
    expect(namesake.className).toContain("mcp-group--unverified");
    expect(namesake.textContent).toContain("Unverified association · Northwind Professional Services");
    fireEvent.click(within(namesake).getByRole("button", { name: "Show emails for Ravi Testcase at Contoso Electronics" }));
    const why = await waitFor(() => namesake.querySelector(".mcp-evidence--unverified"));
    expect(why.textContent).toContain("Possibly part of Northwind Professional Services's employment process — not merged");
    const navigate = vi.fn();
    window.addEventListener("teleautomation:navigate", navigate);
    fireEvent.click(within(why).getByRole("button", { name: "Review in AI Mail Review" }));
    window.removeEventListener("teleautomation:navigate", navigate);
    expect(navigate.mock.calls[0][0].detail.view).toBe("ai-recruitment");
  });
});
