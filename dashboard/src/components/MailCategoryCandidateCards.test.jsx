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
    expect(asha.querySelector(".mcp-pill--companies").textContent).toBe("3 companies");
    expect(asha.querySelector(".mcp-pill--new").textContent).toBe("2 unread");
    expect(asha.querySelector(".mcp-pill--status").textContent).toBe("Joining Confirmed");
    // Each figure once: the count says what it counts, and opened is not repeated.
    expect(within(asha).getByLabelText("6 Selection alerts").textContent).toBe("6 alerts");
    expect(asha.querySelector(".mcp-group__opened")).toBeNull();
    const badges = asha.querySelector(".mcp-group__badges");
    expect(badges.parentElement.className).toContain("mcp-group__head");
    expect([...badges.children].map((b) => b.className.match(/mcp-pill--(\w+)/)[1])).toEqual(["count", "companies", "new", "status"]);
    expect(screen.getByRole("article", { name: "Ravi Testcase" }).querySelector(".mcp-pill--companies").textContent).toBe("1 company");
    expect(screen.getByText("2 Candidates")).toBeInTheDocument();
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
  // Kavya: Northwind with 15 Selection alerts (7 unread) and 1 Interview mail
  // besides; Contoso with 1 opened alert. Invented names.
  const kavya = (over) => g({ candidate_id: "c-kavya", candidate_name: "Kavya Fakename", candidate_email: "kavya@example.com", ...over });
  const NORTHWIND = kavya({ company_key: "northwind", company_name: "Northwind", latest_at: "2026-12-04T10:00:00Z",
    total: 16, unread: 7, read: 9, category_total: 15, category_unread: 7, category_read: 8,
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
  // page's filters, and its counts are its whole history (recruitment_mail_store
  // list_notification_groups).
  function serveFiltered(groups = [NORTHWIND, CONTOSO]) {
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      const params = new URL(String(url), "http://test.invalid").searchParams;
      let body;
      if (String(url).includes("/groups/emails?")) {
        const rows = HISTORY[params.get("company_key")] || [];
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
    expect(figures(await card())).toEqual(["16 alerts", "2 companies", "7 unread"]);
    fireEvent.change(screen.getByLabelText("Company filter"), { target: { value: "northwind" } });
    await waitFor(async () => expect(figures(await card())).toEqual(["15 alerts", "1 company", "7 unread"]));
    const kavyaCard = await card();
    openCandidate(kavyaCard);
    const northwind = await screen.findByRole("article", { name: "Kavya Fakename, Northwind" });
    await waitFor(() => expect(within(northwind).getAllByRole("listitem")).toHaveLength(16));
    // The company card is its name and its emails: no counts, no unread, no status.
    expect(northwind.querySelector(".mcp-group__badges")).toBeNull();
    expect(northwind.querySelector(".mcp-pill")).toBeNull();
    expect(northwind.className).toContain("mcp-group--alone");
    // The history line keeps only what the card above does not say: the one
    // Interview mail. Its unread equals the card's, so it is not repeated.
    expect(northwind.querySelector(".mcp-history__summary").textContent).toBe("All emails with Northwind: 16 (15 Selection, 1 Interview)");
    expect(northwind.querySelector(".mcp-history__unread")).toBeNull();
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
    expect(figures(kavyaCard)).toEqual(["16 alerts", "2 companies", "7 unread"]);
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
    expect(figures(await card())).toEqual(["16 alerts", "2 companies", "7 unread"]);
    // Search narrows Kavya to Contoso: its counts become hers, shown once.
    fireEvent.change(screen.getByLabelText("Search notifications"), { target: { value: "contoso" } });
    await waitFor(async () => expect(figures(await card())).toEqual(["1 alert", "1 company"]));
    openCandidate(await card());
    const contoso = await screen.findByRole("article", { name: "Kavya Fakename, Contoso" });
    await waitFor(() => expect(within(contoso).getAllByRole("listitem")).toHaveLength(1));
    expect(contoso.querySelector(".mcp-pill")).toBeNull();
    // Nothing unread and nothing the card does not already say: no history line.
    expect(contoso.querySelector(".mcp-history__head")).toBeNull();
    // Unread narrows her to Northwind.
    fireEvent.change(screen.getByLabelText("Search notifications"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("tab", { name: /^Unread/ }));
    await waitFor(async () => expect(figures(await card())).toEqual(["15 alerts", "1 company", "7 unread"]));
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
