import { useState, useEffect, useCallback, useMemo, useRef, Fragment } from "react";
import { useRowEdit, ROW_EDIT_CLASS } from "../utils/rowEdit.js";
import AiNodeProgress, { useAiAnalysis } from "../components/AiNodeProgress.jsx";
import { useDialogA11y } from "../hooks/useDialogA11y.js";
import ReferrerPaymentAccounts, {
  fetchReferrerRegistryJson,
} from "./ReferrerPaymentAccounts.jsx";

/**
 * Manage handler payouts — redesigned wide modal.
 * Two-column top row (form | filters), full-width paginated table below.
 * No internal scrolling on desktop.
 */

const ROWS_PER_PAGE = 7;

function todayInputValue() {
  const now = new Date();
  return [
    now.getFullYear(),
    String(now.getMonth() + 1).padStart(2, "0"),
    String(now.getDate()).padStart(2, "0"),
  ].join("-");
}

function currentMonthValue() {
  return todayInputValue().slice(0, 7);
}

// The server verifies a receipt before it saves, and that can outlast the
// proxy in front of it. How long, and how often, the modal looks for a save
// whose answer never arrived.
const SAVE_CHECK_EVERY_MS = 4000;
const SAVE_CHECK_ATTEMPTS = 25;
// A reading of a screenshot takes about a minute -- as long as the proxy waits --
// so the server answers the request that starts it at once and the page collects
// the answer: how often it asks, and for how long before it gives up.
const READ_POLL_EVERY_MS = 2000;
const READ_POLL_ATTEMPTS = 150;
const READ_POLL_FAILURES = 5;
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function selectedMonthValue(value) {
  return /^\d{4}-\d{2}$/.test(String(value || "")) ? String(value) : "all";
}

function formatMonthLabel(value) {
  if (!/^\d{4}-\d{2}$/.test(String(value || ""))) return String(value || "");
  const [year, month] = value.split("-").map(Number);
  return new Intl.DateTimeFormat("en-IN", {
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(Date.UTC(year, month - 1, 1)));
}

/**
 * What the balance on screen is called. A past month's figure is what was owed
 * when that month ended: a payment dated later counts in its own month, so
 * calling it "currently owed" made a settled referrer look unpaid.
 */
function owedLabel(month) {
  if (/^\d{4}-\d{2}$/.test(String(month || "")) && month < currentMonthValue()) {
    return `Owed at end of ${formatMonthLabel(month)}`;
  }
  return "Currently owed";
}

function isValidExpenseRecord(row) {
  const status = String(row?.status || "").trim().toLowerCase();
  const amount = Number(row?.amount);
  return (
    !["cancelled", "canceled", "deleted", "invalid", "rejected"].includes(status) &&
    Number.isFinite(amount) &&
    amount > 0
  );
}

export default function PayoutModal({
  handlerNames = [],
  topPerformers = [],
  ownedSummary,
  initialMonth = "all",
  onClose,
  onChanged,
  // injected from parent so we don't re-import
  apiBase,
  categories,
  categoryLabels,
  formatCurrency,
  formatDate,
}) {
  const ve = apiBase;
  const B0 = categories;
  const Ex = categoryLabels;
  const Jc = formatCurrency;
  const rR = formatDate;

  const [entries, setEntries] = useState([]);
  // Accounting entries deliberately follow the selected Earnings period: they
  // drive the outstanding-balance calculation. History must not share that
  // filter, though. A real payment filed in October still needs to be visible
  // when this dialog was opened from August or September.
  const [historyEntries, setHistoryEntries] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [filterHandler, setFilterHandler] = useState("all");
  // Keep payout validation in the same accounting period that launched the
  // modal. Without this, a July earnings view silently fetched all-time stats,
  // which excluded July's monthly salary and capped settlement at commission.
  const [filterMonth, setFilterMonth] = useState(() => selectedMonthValue(initialMonth));
  const [historyMonth, setHistoryMonth] = useState(() => {
    const selected = selectedMonthValue(initialMonth);
    return selected === "all" ? currentMonthValue() : selected;
  });
  const [editId, setEditId] = useState(null);
  const [form, setForm] = useState(() => ({
    reference: "",
    amount: "",
    category: "commission",
    note: "",
    date: todayInputValue(),
  }));
  const [saving, setSaving] = useState(false);
  // Set while the modal is finding out whether a save that got no answer
  // actually happened. The save is never repeated in the meantime.
  const [checking, setChecking] = useState("");
  const aliveRef = useRef(true);
  useEffect(() => () => { aliveRef.current = false; }, []);
  // Saving a proof runs AI payment verification server-side, so the button
  // alone cannot explain the wait: the node verifying the screenshot is shown
  // beside it, then who verified it and how long it took. Null until a
  // screenshot is sent.
  const {
    analysis: proofAnalysis,
    begin: beginProofAnalysis,
    reset: resetProofAnalysis,
  } = useAiAnalysis(ve);
  const [proofFile, setProofFile] = useState(null);
  // What reading the attached screenshot established for a new expense. The amount
  // saved is the one read off it, never one typed in: null until a screenshot is
  // attached, then reading / ok (with the amount) / failed (with why).
  const [reading, setReading] = useState(null);
  const readSeqRef = useRef(0);
  const proofInputRef = useRef(null);
  const [previewProof, setPreviewProof] = useState(null);
  const [page, setPage] = useState(0);
  const [showPaymentAccounts, setShowPaymentAccounts] = useState(false);
  const [success, setSuccess] = useState("");
  const [showCommBreakdown, setShowCommBreakdown] = useState(false);
  const [commCandidates, setCommCandidates] = useState(null);
  const [loadingComm, setLoadingComm] = useState(false);
  const [referrerRecords, setReferrerRecords] = useState([]);

  // ── Data fetching ──
  const fetchData = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const params = new URLSearchParams();
      if (filterMonth !== "all") params.set("month", filterMonth);
      const res = await (await fetch(`${ve}/handler-expenses?${params.toString()}`)).json();
      if (res.status === "ok") {
        setEntries(res.expenses || []);
      } else {
        setError(res.message || "Failed to load");
      }
    } catch (err) {
      setError(err.message || "Network error");
    } finally {
      setLoading(false);
    }
  }, [filterMonth, ve]);

  useEffect(() => { fetchData(); }, [fetchData]);

  const fetchHistory = useCallback(async () => {
    if (filterHandler === "all") {
      setHistoryEntries([]);
      setHistoryLoading(false);
      return;
    }
    setHistoryLoading(true);
    try {
      // No `month` here. The History month control below is intentionally a
      // date filter over this referrer's complete, existing ledger; it does
      // not alter the accounting-period balance above.
      const params = new URLSearchParams({ reference: filterHandler });
      const res = await (await fetch(`${ve}/handler-expenses?${params.toString()}`)).json();
      if (res.status === "ok") {
        setHistoryEntries(res.expenses || []);
      } else {
        setError(res.message || "Failed to load expense history");
      }
    } catch (err) {
      setError(err.message || "Network error");
    } finally {
      setHistoryLoading(false);
    }
  }, [filterHandler, ve]);

  useEffect(() => { fetchHistory(); }, [fetchHistory]);

  useEffect(() => {
    let cancelled = false;
    fetchReferrerRegistryJson(ve, "/referrers")
      .then((payload) => {
        if (!cancelled) {
          setReferrerRecords(payload.referrers || []);
        }
      })
      .catch((err) => {
        if (!cancelled) setError(err.message || "Could not load referrers");
      });
    return () => { cancelled = true; };
  }, [ve]);

  // Escape, the Tab trap and focus restoration all come from the shared
  // hook. Escape is suppressed while an inline row edit is open so it
  // cancels the edit rather than discarding the whole dialog.
  const dialogRef = useDialogA11y(true, onClose, { closeOnEscape: !editId });

  // ── Derived data ──
  const filtered = useMemo(() => {
    if (filterHandler === "all") return [];
    let list = entries;
    const lc = filterHandler.toLowerCase();
    list = list.filter(r => (r.reference || "").toLowerCase() === lc);
    return list;
  }, [entries, filterHandler]);

  // Fetch handler-specific stats when handler or period changes
  const [handlerStats, setHandlerStats] = useState(null);
  const [handlerStatsLoading, setHandlerStatsLoading] = useState(false);
  const [handlerStatsRevision, setHandlerStatsRevision] = useState(0);
  useEffect(() => {
    if (filterHandler === "all") {
      setHandlerStats(null);
      setHandlerStatsLoading(false);
      return;
    }
    let cancelled = false;
    setHandlerStatsLoading(true);
    const params = new URLSearchParams();
    if (filterMonth !== "all") params.set("month", filterMonth);
    params.set("reference", filterHandler);
    fetch(`${ve}/candidates/stats?${params.toString()}`, { credentials: "include" })
      .then(r => r.json())
      .then(res => {
        if (cancelled) return;
        const stats = res.stats || res;
        const perfs = stats.top_performers || [];
        const lc = filterHandler.toLowerCase().trim();
        const perf = perfs.find(p => (p.name || "").toLowerCase().trim() === lc || (p.ref_key || "").toLowerCase().trim() === lc);
        setHandlerStats(perf || null);
      })
      .catch(() => { if (!cancelled) setHandlerStats(null); })
      .finally(() => { if (!cancelled) setHandlerStatsLoading(false); });
    return () => { cancelled = true; };
  }, [filterHandler, filterMonth, ve, handlerStatsRevision]);

  const owed = useMemo(() => {
    // April & May 2026 are fully settled — no balance
    if (filterMonth === "2026-04" || filterMonth === "2026-05") return 0;
    // Use handler-specific stats fetched for this period
    if (filterHandler !== "all") {
      if (!handlerStats) return 0;
      const net = Number(handlerStats.net_payable) || 0;
      return net + filtered.reduce((s, r) => s + (Number(r.amount) || 0), 0);
    }
    // Fallback to parent's ownedSummary for the all-referrers view.
    return Number(ownedSummary?.owed) || 0;
  }, [ownedSummary, filterHandler, filterMonth, handlerStats, filtered]);
  const paidOut = useMemo(() => filtered.reduce((s, r) => s + (Number(r.amount) || 0), 0), [filtered]);
  const balance = owed - paidOut;

  const allHandlers = useMemo(() => {
    const map = new Map();
    handlerNames.forEach(n => map.set(n.toLowerCase(), n));
    entries.forEach(r => { const n = (r.reference || "").trim(); if (n) map.set(n.toLowerCase(), n); });
    return [...map.values()].sort((a, b) => a.localeCompare(b));
  }, [entries, handlerNames]);
  const referrerOptions = useMemo(() => {
    if (referrerRecords.length) {
      return referrerRecords
        .filter((row) => row.is_active !== false)
        .map((row) => ({ id: row.id, name: row.name }))
        .sort((a, b) => a.name.localeCompare(b.name));
    }
    return allHandlers.map((name) => ({ id: name, name }));
  }, [allHandlers, referrerRecords]);
  const selectedReferrerId = filterHandler === "all"
    ? "all"
    : referrerOptions.find(
      (row) => row.name.toLowerCase() === filterHandler.toLowerCase()
    )?.id || filterHandler;

  // Keep handler selection valid after entries reload (case-insensitive match)
  useEffect(() => {
    if (filterHandler === "all") return;
    const lc = filterHandler.toLowerCase();
    const match = allHandlers.find(h => h.toLowerCase() === lc);
    if (match && match !== filterHandler) {
      setFilterHandler(match); // normalize casing to match dropdown option
    }
  }, [allHandlers, filterHandler]);

  // Fetch commission breakdown candidates when expanded
  useEffect(() => {
    if (!showCommBreakdown || filterHandler === "all") { setCommCandidates(null); return; }
    let cancelled = false;
    setLoadingComm(true);
    const params = new URLSearchParams();
    if (filterMonth !== "all") params.set("month", filterMonth);
    params.set("reference", filterHandler);
    fetch(`${ve}/candidates?${params.toString()}`, { credentials: "include" })
      .then(r => r.json())
      .then(res => { if (!cancelled && res.status === "ok") setCommCandidates(res.candidates || []); })
      .catch(() => {})
      .finally(() => { if (!cancelled) setLoadingComm(false); });
    return () => { cancelled = true; };
  }, [showCommBreakdown, filterHandler, filterMonth, ve]);

  // Reset commission breakdown when handler changes
  useEffect(() => { setShowCommBreakdown(false); setCommCandidates(null); }, [filterHandler]);

  const historyMonthOptions = useMemo(() => {
    const values = new Set([currentMonthValue()]);
    if (historyMonth !== "all") values.add(historyMonth);
    // The month being filed must be selectable even when it has no expenses
    // yet. Without this, filing the first expense of a month is impossible:
    // the month only appears once a row already exists in it.
    const enteredMonth = String(form.date || "").slice(0, 7);
    if (/^\d{4}-\d{2}$/.test(enteredMonth)) values.add(enteredMonth);
    historyEntries.forEach((row) => {
      const value = String(row.date || "").slice(0, 7);
      if (/^\d{4}-\d{2}$/.test(value)) values.add(value);
    });
    return [
      ...[...values]
        .sort((left, right) => right.localeCompare(left))
        .map((value) => ({ value, label: formatMonthLabel(value) })),
      { value: "all", label: "All months" },
    ];
  }, [historyEntries, historyMonth, form.date]);

  const historyFiltered = useMemo(() => {
    return historyEntries.filter((row) => (
      isValidExpenseRecord(row) &&
      (historyMonth === "all" || String(row.date || "").startsWith(historyMonth))
    ));
  }, [historyEntries, historyMonth]);
  const historyTotal = useMemo(
    () => historyFiltered.reduce((sum, row) => sum + Number(row.amount), 0),
    [historyFiltered],
  );
  const accountingEntryIds = useMemo(
    () => new Set(entries.map((row) => row.id)),
    [entries],
  );

  // ── Pagination ──
  const totalPages = Math.max(1, Math.ceil(historyFiltered.length / ROWS_PER_PAGE));
  const pagedRows = historyFiltered.slice(page * ROWS_PER_PAGE, (page + 1) * ROWS_PER_PAGE);
  // Reset page when filters change
  useEffect(() => { setPage(0); }, [filterHandler, filterMonth, historyMonth]);

  // ── Form helpers ──
  function resetForm() {
    setEditId(null);
    setProofFile(null);
    readSeqRef.current += 1;
    setReading(null);
    if (proofInputRef.current) proofInputRef.current.value = "";
    setForm({
      reference: filterHandler !== "all" ? filterHandler : "",
      amount: "",
      category: "commission",
      note: "",
      date: todayInputValue(),
    });
  }

  function hasUnsavedExpense() {
    return Boolean(
      editId ||
      String(form.amount || "").trim() ||
      String(form.note || "").trim() ||
      proofFile
    );
  }

  async function handleReferrerChange(value) {
    const selected = referrerOptions.find((row) => row.id === value);
    const nextName = selected?.name || "";
    if (!nextName || nextName === filterHandler) return;

    if (filterHandler !== "all" && hasUnsavedExpense()) {
      const confirmationApi = window.__TA_CONFIRM_VALUE__?.confirm;
      const confirmed = confirmationApi
        ? await confirmationApi({
          title: "Switch referrer?",
          message: "Changing the referrer will clear the unsaved expense details. Continue?",
          confirmLabel: "Switch referrer",
        })
        : window.confirm("Changing the referrer will clear the unsaved expense details. Continue?");
      if (!confirmed) return;
    }

    setFilterHandler(nextName);
    setEditId(null);
    setProofFile(null);
    readSeqRef.current += 1;
    setReading(null);
    resetProofAnalysis();
    if (proofInputRef.current) proofInputRef.current.value = "";
    setForm({
      reference: nextName,
      amount: "",
      category: "commission",
      note: "",
      date: todayInputValue(),
    });
    setError("");
    setSuccess("");
  }

  function startEdit(row) {
    resetProofAnalysis();
    readSeqRef.current += 1;
    setReading(null);
    setEditId(row.id);
    setFilterHandler(row.reference || "all");
    setForm({
      reference: row.reference || "",
      amount: String(row.amount || ""),
      category: row.category || "other",
      note: row.note || "",
      date: row.date || todayInputValue(),
    });
  }

  async function handleSubmit(ev) {
    ev?.preventDefault?.();
    if (saving) return;
    setSuccess("");
    if (filterHandler === "all") {
      setError("Select one referrer before saving an expense.");
      return;
    }
    const selectedReferrer = referrerOptions.find(
      (row) => row.name.toLowerCase() === filterHandler.toLowerCase(),
    );
    if (!selectedReferrer) {
      setError("Selected referrer is not present in the current registry.");
      return;
    }
    const handlerRef = selectedReferrer.name;
    // A new expense is saved at the amount read off its screenshot; only an edit
    // has an amount typed in.
    const amt = editId ? Number(form.amount) : (reading?.state === "ok" ? reading.amount : 0);
    const previousAmount = editId
      ? Number(entries.find((row) => row.id === editId)?.amount) || 0
      : 0;
    if (!editId && !proofFile) { setError("Payment screenshot is required"); return; }
    if (!editId && reading?.state === "reading") { setError("Wait for the amount to be read from the screenshot."); return; }
    if (!editId && reading?.state !== "ok") {
      setError(reading?.message || "The amount has not been read from the screenshot. Attach it again.");
      return;
    }
    if (!Number.isFinite(amt) || amt <= 0) { setError("Amount must be greater than zero"); return; }
    const editableLimit = Math.max(0, balance) + (
      editId ? Number(entries.find((row) => row.id === editId)?.amount) || 0 : 0
    );
    if (amt > editableLimit) {
      setError(`Expense amount cannot exceed the current outstanding amount of ${Jc(editableLimit)}.`);
      return;
    }
    const confirmationMessage = `${Jc(amt)}${editId ? "" : " (read from the screenshot)"} will be deducted from ${handlerRef}’s outstanding amount. Continue?`;
    const confirmationApi = window.__TA_CONFIRM_VALUE__?.confirm;
    const confirmed = confirmationApi
      ? await confirmationApi({
        title: editId ? "Save expense changes?" : "Save expense?",
        message: confirmationMessage,
        confirmLabel: editId ? "Save changes" : "Save expense",
      })
      : window.confirm(confirmationMessage);
    if (!confirmed) return;
    setSaving(true);
    setError("");
    // Every path that sends the screenshot finishes this with the server's
    // answer -- refusals included -- so the status never outlives the request.
    let run = null;
    try {
      let res;
      if (editId) {
        // Step 1: PATCH text fields as JSON
        res = await (await fetch(`${ve}/handler-expenses/${editId}`, {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reference: handlerRef, amount: amt, category: form.category, note: form.note.trim(), date: form.date }),
        })).json();
        if (res.status !== "ok") { setError(res.message || "Save failed"); return; }
        // Step 2: If new proof file, upload separately
        if (proofFile) {
          const fd = new FormData();
          fd.append("file", proofFile);
          run = beginProofAnalysis();
          fd.append("analysis_id", run.id);
          const proofRes = await (await fetch(`${ve}/handler-expenses/${editId}/proofs`, { method: "POST", body: fd })).json();
          run.finish(proofRes.analysis, { ok: proofRes.status === "ok", failureLabel: "Not verified" });
          if (proofRes.status !== "ok") { setError(proofRes.message || "Proof upload failed, but fields saved"); }
        }
      } else {
        const fd = new FormData();
        fd.append("reference", handlerRef);
        fd.append("amount", String(amt));
        fd.append("category", form.category);
        fd.append("note", form.note.trim());
        fd.append("date", form.date);
        fd.append("file", proofFile);
        // The screenshot was read when it was attached and the server reuses that
        // reading; the amount sent is the figure the operator confirmed, which the
        // server saves only if it is still the one on the screenshot.
        res = await saveNewExpense(fd, { reference: handlerRef, amount: amt, date: form.date });
      }
      if (res.status !== "ok") { setError(res.message || "Save failed"); return; }
      // What the server stored is what is reported -- never the form's value
      // or the balance on screen.
      const saved = res.expense && typeof res.expense === "object" ? res.expense : {};
      const savedAmount = Number(saved.amount);
      const confirmedAmount = Number.isFinite(savedAmount) && savedAmount > 0 ? savedAmount : amt;
      const savedMonth = String(saved.date || form.date || "").slice(0, 7);
      const savedMonthValid = /^\d{4}-\d{2}$/.test(savedMonth);
      // A month's balance and list count only payouts dated in that month or
      // earlier. An expense dated in another month than the one this modal is
      // showing (today's, while the page was on last month) would leave the
      // owed figure and the history looking untouched -- as if nothing saved.
      // The modal moves to the month the expense belongs to.
      const movesPeriod = savedMonthValid && filterMonth !== "all" && savedMonth !== filterMonth;
      const deductionDelta = confirmedAmount - previousAmount;
      if (movesPeriod) {
        setHandlerStats(null);
        setHandlerStatsLoading(true);
        setEntries([]);
        setLoading(true);
        setFilterMonth(savedMonth);
      } else {
        setHandlerStats((current) => current
          ? { ...current, net_payable: (Number(current.net_payable) || 0) - deductionDelta }
          : current);
      }
      // The history month follows the saved expense so the new row is in view.
      if (savedMonthValid) setHistoryMonth((current) => (current === "all" ? current : savedMonth));
      resetForm();
      // On a move, the new month's data loads from the state change itself.
      if (!movesPeriod) await fetchData();
      await fetchHistory();
      setHandlerStatsRevision((revision) => revision + 1);
      let notice;
      if (editId) {
        notice = confirmedAmount === previousAmount
          ? "Expense updated."
          : `Expense updated. Now ${Jc(confirmedAmount)} (was ${Jc(previousAmount)}).`;
      } else {
        notice = `Expense added successfully. ${Jc(confirmedAmount)} was deducted from the amount owed.`;
        if (confirmedAmount !== amt) notice += ` Saved as ${Jc(confirmedAmount)}, not the ${Jc(amt)} ${editId ? "entered" : "confirmed"}.`;
        if (res.recovered) notice += " The server was slow to answer, but the expense was saved once.";
      }
      if (movesPeriod) {
        notice += ` It is dated ${formatMonthLabel(savedMonth)}, so the figures below now show ${formatMonthLabel(savedMonth)}.`;
      }
      setSuccess(notice);
      onChanged?.();
    } catch (err) {
      setError(err.message || "Network error");
      // No answer names no node.
      run?.finish(null, { ok: false, failureLabel: "Not saved" });
    }
    finally { setSaving(false); }
  }

  /**
   * Read the amount off a newly attached screenshot. The server saves nothing:
   * it answers with the one amount the screenshot establishes, or why it
   * establishes none (unreadable, ambiguous, not a payment to this referrer,
   * already recorded). Until it answers there is no amount, and a screenshot
   * attached in the meantime supersedes this one.
   */
  async function readScreenshot(file, referrerName) {
    const seq = readSeqRef.current + 1;
    readSeqRef.current = seq;
    setReading({ state: "reading" });
    setForm((current) => ({ ...current, amount: "" }));
    const run = beginProofAnalysis();
    let res;
    try {
      const fd = new FormData();
      fd.append("reference", referrerName);
      fd.append("file", file);
      fd.append("category", form.category);
      fd.append("date", form.date);
      // A newly attached screenshot is read afresh, never from an earlier reading.
      fd.append("fresh", "1");
      fd.append("analysis_id", run.id);
      const started = await (await fetch(`${ve}/handler-expenses/extract`, { method: "POST", body: fd })).json();
      // Either the request was refused outright, or the reading has begun.
      res = started.status === "pending" ? await collectReading(started.read_id, seq) : started;
    } catch {
      res = { status: "error", message: "The server did not answer, so the amount could not be read. Attach the screenshot again." };
    }
    if (!res || seq !== readSeqRef.current || !aliveRef.current) return;
    run.finish(res.analysis ?? null, { ok: res.status === "ok", failureLabel: "Not read" });
    const amount = Number(res.amount);
    if (res.status === "ok" && Number.isFinite(amount) && amount > 0) {
      setReading({ state: "ok", amount, corroborated: Boolean(res.corroborated) });
      setForm((current) => ({ ...current, amount: String(amount) }));
    } else {
      setReading({ state: "failed", message: res.message || "The amount could not be read from this screenshot." });
    }
  }

  /**
   * Collect the answer to a reading the server is carrying out. One poll that
   * fails says nothing -- the reading carries on without the page -- so only a run
   * of failures, or too long a wait, ends it. Null when a newer screenshot, or
   * closing the modal, has made the answer unwanted.
   */
  async function collectReading(readId, seq) {
    let failures = 0;
    for (let attempt = 0; attempt < READ_POLL_ATTEMPTS; attempt += 1) {
      await wait(READ_POLL_EVERY_MS);
      if (seq !== readSeqRef.current || !aliveRef.current) return null;
      try {
        const answer = await (await fetch(`${ve}/handler-expenses/extract/${readId}`)).json();
        failures = 0;
        if (answer.status !== "pending") return answer;
      } catch {
        failures += 1;
        if (failures >= READ_POLL_FAILURES) {
          return { status: "error", message: "The server stopped answering while the screenshot was being read. Attach it again." };
        }
      }
    }
    return { status: "error", message: "Reading the screenshot is taking too long. Attach it again." };
  }

  /** One referrer's expenses as the server holds them, or null if unreadable. */
  async function listExpensesFor(reference) {
    try {
      const params = new URLSearchParams({ reference });
      const res = await (await fetch(`${ve}/handler-expenses?${params.toString()}`)).json();
      return res.status === "ok" && Array.isArray(res.expenses) ? res.expenses : null;
    } catch {
      return null;
    }
  }

  /**
   * Saving verifies the receipt first, which can take longer than the proxy
   * allows. A timeout, a dropped connection or an error page says nothing
   * about whether the expense was saved -- the server carries on regardless --
   * so reporting it as a failure made the operator file the same payment
   * again. An answer that is not the server's own is checked against what the
   * server now holds instead.
   */
  async function saveNewExpense(formData, { reference, amount, date }) {
    const before = await listExpensesFor(reference);
    try {
      const response = await fetch(`${ve}/handler-expenses`, { method: "POST", body: formData });
      return await response.json();
    } catch {
      // No usable answer: the expense may or may not exist.
    }
    return confirmSavedExpense({ reference, amount, date, before });
  }

  async function confirmSavedExpense({ reference, amount, date, before }) {
    const known = new Set((before || []).map((row) => row.id));
    const sameExpense = (row) => String(row.reference || "").trim().toLowerCase() === reference.trim().toLowerCase()
      && Number(row.amount) === amount
      && String(row.date || "").slice(0, 10) === date;
    setChecking("The server did not answer in time. Checking whether the expense was saved. Do not save it again.");
    try {
      for (let attempt = 0; attempt < SAVE_CHECK_ATTEMPTS; attempt += 1) {
        if (attempt) await wait(SAVE_CHECK_EVERY_MS);
        if (!aliveRef.current) return { status: "error", message: "" };
        const rows = before ? await listExpensesFor(reference) : null;
        const found = rows?.find((row) => !known.has(row.id) && sameExpense(row));
        if (found) return { status: "ok", expense: found, recovered: true };
      }
    } finally {
      if (aliveRef.current) setChecking("");
    }
    return {
      status: "error",
      message: "The server did not confirm this expense. It may still be processing, so check the history before saving it again. "
        + "The same receipt cannot be saved twice.",
    };
  }

  async function handleDelete(row) {
    const ok = await window.__TA_CONFIRM_VALUE__?.confirm?.({
      title: 'Delete payout?',
      message: `Remove ₹${row.amount.toLocaleString("en-IN")} payout for ${row.reference}?`,
      confirmLabel: 'Delete',
      variant: 'danger',
    });
    if (!ok) return;
    try {
      const res = await (await fetch(`${ve}/handler-expenses/${row.id}`, { method: "DELETE" })).json();
      if (res.status === "ok") {
        if (editId === row.id) resetForm();
        setHandlerStats((current) => current
          ? { ...current, net_payable: (Number(current.net_payable) || 0) + (Number(row.amount) || 0) }
          : current);
        fetchData();
        fetchHistory();
        setHandlerStatsRevision((revision) => revision + 1);
        onChanged?.();
      }
      else setError(res.message || "Delete failed");
    } catch (err) { setError(err.message || "Network error"); }
  }

  // Row click opens an editable entry in the form above (Daily Ops row-click
  // Edit); Delete sits beside Save changes while it is open.
  const rowProps = useRowEdit(startEdit);
  const editingRow = editId ? entries.find((entry) => entry.id === editId) : null;

  function clearFilters() { setFilterHandler("all"); setFilterMonth("all"); }
  const filtersActive = filterHandler !== "all" || filterMonth !== "all";

  const selectedName = filterHandler === "all" ? "" : filterHandler;
  const currentOutstanding = Math.max(0, balance);
  // More recorded as paid than was owed. Showing it as ₹0 owed made the same
  // payment filed four times look like a correct, settled balance.
  const overpaid = Math.max(0, -balance);
  const owedText = owedLabel(filterMonth);

  return <Fragment>
    <div className="cand-modal-backdrop" onClick={ev => ev.target === ev.currentTarget && onClose?.()}>
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="payout-modal-title"
        className="payout-modal payout-modal--expense"
      >
        <header className="payout-modal__header payout-modal__header--expense">
          <div className="payout-modal__heading">
            <h3 className="payout-modal__title" id="payout-modal-title">
              {showPaymentAccounts ? "Manage referrers" : "Add Referrer Expense"}
            </h3>
            {!showPaymentAccounts && selectedName && (
              <div className="payout-modal__summary">
                <span>Referrer: <strong>{selectedName}</strong></span>
                <span>{owedText}: <strong>{handlerStatsLoading ? "Loading…" : Jc(currentOutstanding)}</strong></span>
                {!handlerStatsLoading && overpaid > 0 && (
                  <span className="payout-modal__overpaid" role="alert">
                    Overpaid by <strong>{Jc(overpaid)}</strong>: more is recorded as paid than was owed. Check for a duplicate expense.
                  </span>
                )}
              </div>
            )}
          </div>
          <button
            type="button"
            className="cand-btn cand-btn--ghost cand-btn--xs payout-modal__accounts-action"
            onClick={() => setShowPaymentAccounts((value) => !value)}
            title={filterHandler === "all"
              ? "Review referrer status (Active / Inactive / All) and payment accounts"
              : undefined}
          >
            {showPaymentAccounts ? "Back to expense" : "Manage referrers"}
          </button>
          <button type="button" className="cand-modal-close" onClick={onClose} aria-label="Close">×</button>
        </header>

        {showPaymentAccounts ? (
          <div className="payout-modal__accounts-view">
            <ReferrerPaymentAccounts apiBase={ve} referrerName={filterHandler} />
          </div>
        ) : (
          <>
            <form className="payout-modal__form-section" onSubmit={handleSubmit}>
              <div className="payout-modal__expense-row payout-modal__expense-row--primary">
                <label className="payout-modal__field">
                  <span className="cand-field-label">Referrer *</span>
                  <select
                    className="cand-input payout-modal__input"
                    value={selectedReferrerId}
                    onChange={ev => handleReferrerChange(ev.target.value)}
                    required
                  >
                    <option value="all" disabled>Select referrer</option>
                    {referrerOptions.map(row => <option value={row.id} key={row.id}>{row.name}</option>)}
                  </select>
                </label>
                <label className="payout-modal__field">
                  <span className="cand-field-label">Expense amount (₹) *</span>
                  {/* A new expense's amount is read off its screenshot, so the field
                      only shows it; an edit keeps a typed amount. */}
                  <input
                    className="cand-input payout-modal__input"
                    type="number"
                    min="1"
                    step="1"
                    max={editId
                      ? currentOutstanding + (Number(entries.find((row) => row.id === editId)?.amount) || 0)
                      : currentOutstanding || undefined}
                    value={form.amount}
                    onChange={ev => setForm(current => ({ ...current, amount: ev.target.value }))}
                    placeholder={editId ? "5000" : "Read from the screenshot"}
                    readOnly={!editId}
                    disabled={filterHandler === "all"}
                    required
                  />
                </label>
                <label className="payout-modal__field">
                  <span className="cand-field-label">Expense date *</span>
                  <input
                    className="cand-input payout-modal__input"
                    type="date"
                    value={form.date}
                    onChange={ev => setForm(current => ({ ...current, date: ev.target.value }))}
                    disabled={filterHandler === "all"}
                    required
                  />
                </label>
                <label className="payout-modal__field">
                  <span className="cand-field-label">History month</span>
                  <select
                    className="cand-input payout-modal__input"
                    value={historyMonth}
                    onChange={(event) => setHistoryMonth(event.target.value)}
                    aria-label="Filter expense history by month"
                    disabled={filterHandler === "all"}
                  >
                    {historyMonthOptions.map((option) => (
                      <option value={option.value} key={option.value}>{option.label}</option>
                    ))}
                  </select>
                </label>
              </div>

              <div className="payout-modal__expense-row payout-modal__expense-row--secondary">
                <label className="payout-modal__field payout-modal__note-field">
                  <span className="cand-field-label">Note / reason</span>
                  <input
                    className="cand-input payout-modal__input"
                    value={form.note}
                    onChange={ev => setForm(current => ({ ...current, note: ev.target.value }))}
                    placeholder="e.g. Interview expense, travel expense, refund or adjustment"
                    disabled={filterHandler === "all"}
                  />
                </label>
                <div
                  className={`cand-payout-attach${proofFile ? " cand-payout-attach--done" : ""}`}
                  onClick={() => {
                    if (filterHandler !== "all") proofInputRef.current?.click();
                  }}
                  onKeyDown={ev => {
                    if (
                      filterHandler !== "all" &&
                      (ev.key === "Enter" || ev.key === " ")
                    ) proofInputRef.current?.click();
                  }}
                  role="button"
                  tabIndex={filterHandler === "all" ? -1 : 0}
                  aria-disabled={filterHandler === "all"}
                  title={proofFile ? "Screenshot attached — click to replace" : editId ? "Attach new screenshot (optional)" : "Attach expense screenshot (required)"}
                >
                  <input
                    ref={proofInputRef}
                    type="file"
                    accept="image/*"
                    disabled={filterHandler === "all"}
                    onChange={ev => {
                      const file = ev.target.files?.[0];
                      if (!file) return;
                      if (!/^image\//.test(file.type || "")) { setError("Only image files allowed"); return; }
                      if (file.size > 8 * 1024 * 1024) { setError("File too large (max 8 MB)"); return; }
                      setProofFile(file);
                      // A new screenshot has not been read by any node yet.
                      resetProofAnalysis();
                      setError("");
                      if (!editId) readScreenshot(file, filterHandler);
                      // Choosing the same file again must read it again.
                      ev.target.value = "";
                    }}
                    hidden
                  />
                  <span className="cand-payout-attach-icon">{proofFile ? "✓" : "📷"}</span>
                  <span className="cand-payout-attach-text">
                    {/* Described, never named: a phone's file name is a hash or a
                        timestamp, and says nothing about the payment. */}
                    {proofFile ? "Screenshot attached" : editId ? "Replace screenshot" : "Attach screenshot *"}
                  </span>
                </div>
                {editingRow && <button type="button" className="cand-btn cand-btn--ghost row-modal__delete" onClick={() => handleDelete(editingRow)} disabled={saving}>Delete</button>}
                {editId && <button type="button" className="cand-btn cand-btn--ghost" onClick={resetForm}>Cancel edit</button>}
                <button
                  type="submit"
                  className="cand-btn cand-btn--primary payout-modal__save"
                  disabled={saving || handlerStatsLoading || filterHandler === "all" || (!editId && (!proofFile || reading?.state !== "ok"))}
                >
                  {checking ? "Checking…" : saving ? "Saving…" : editId ? "Save changes" : "Save expense"}
                </button>
                {proofAnalysis && (
                  <AiNodeProgress
                    analysis={proofAnalysis}
                    className="payout-modal__ai-status"
                  />
                )}
              </div>

              {!editId && reading?.state === "reading" && (
                <div className="payout-modal__reading" role="status">Reading the amount from the screenshot…</div>
              )}
              {!editId && reading?.state === "ok" && (
                <div className="payout-modal__reading payout-modal__reading--ok" role="status">
                  Read from the screenshot: <strong>{Jc(reading.amount)}</strong>. Check that it matches the payment before saving.
                  {reading.corroborated ? " The same amount appears more than once on it." : ""}
                </div>
              )}
              {!editId && reading?.state === "failed" && (
                <div className="payout-modal__reading payout-modal__reading--failed" role="alert">
                  {reading.message} <strong>Nothing can be saved until the amount is read.</strong>
                </div>
              )}
              {checking && <div className="payout-modal__checking" role="status">{checking}</div>}
              {error && <div className="cand-modal-error payout-modal__error" role="alert">{error}</div>}
              {/* The owed figure is the header's own, read live: this message
                  and the header can never disagree about it. */}
              {success && (
                <div className="payout-modal__success" role="status">
                  {success}{" "}
                  <span className="payout-modal__success-owed">
                    {owedText}: <strong>{handlerStatsLoading ? "Loading…" : Jc(currentOutstanding)}</strong>.
                  </span>
                </div>
              )}
            </form>

            <section className="payout-modal__history" aria-labelledby="recent-expenses-title">
              <div className="payout-modal__history-head">
                <h4 id="recent-expenses-title">Recent expense history</h4>
                <div className="payout-modal__history-summary">
                  <span>{historyFiltered.length} entr{historyFiltered.length === 1 ? "y" : "ies"}</span>
                  <strong>Total expenses: {Jc(historyTotal)}</strong>
                </div>
              </div>
              <div className="payout-modal__table-area">
                {filterHandler === "all" ? (
                  <div className="cand-exp-empty">Select a referrer to view recent expenses.</div>
                ) : loading || historyLoading ? <div className="cand-exp-empty">Loading…</div> : historyFiltered.length === 0 ? (
                  <div className="cand-exp-empty">
                    {historyMonth === "all"
                      ? "No expenses found."
                      : `No expenses found for ${formatMonthLabel(historyMonth)}.`}
                  </div>
                ) : (
                  <table className="payout-modal__table">
                    <thead><tr>
                      <th className="payout-col--amount">Amount</th>
                      <th className="payout-col--date">Date</th>
                      <th className="payout-col--classification">Classification</th>
                      <th className="payout-col--note">Note</th>
                      <th className="payout-col--proof">Proof</th>
                    </tr></thead>
                    <tbody>
                      {pagedRows.map(row => (
                        <tr className={`payout-modal__row${accountingEntryIds.has(row.id) ? ` ${ROW_EDIT_CLASS}` : ""}${editId === row.id ? " payout-modal__row--editing" : ""}`} key={row.id} data-editable={accountingEntryIds.has(row.id) ? "true" : undefined} {...rowProps(row, `${Jc(row.amount)} on ${rR(row.date)}`, accountingEntryIds.has(row.id))}>
                          <td className="payout-col--amount payout-col--amount-positive" data-label="Amount">{Jc(row.amount)}</td>
                          <td className="payout-col--date" data-label="Date">{rR(row.date)}</td>
                          <td className="payout-col--classification" data-label="Classification">Handler Expense</td>
                          <td className="payout-col--note" data-label="Note">{row.note || <em>—</em>}</td>
                          <td className="payout-col--proof" data-label="Proof">
                            {(row.proofs?.length > 0)
                              ? <button type="button" className="cand-link" onClick={() => setPreviewProof(row.proofs[0])}>View proof</button>
                              : <em>—</em>}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
              {totalPages > 1 && (
                <div className="payout-modal__pagination">
                  <button type="button" className="cand-btn cand-btn--ghost cand-btn--xs" disabled={page === 0} onClick={() => setPage(p => p - 1)}>← Previous</button>
                  <span className="payout-modal__page-info">Page {page + 1} of {totalPages}</span>
                  <button type="button" className="cand-btn cand-btn--ghost cand-btn--xs" disabled={page >= totalPages - 1} onClick={() => setPage(p => p + 1)}>Next →</button>
                </div>
              )}
            </section>
          </>
        )}
      </div>
    </div>

    {/* Lightbox for proof preview */}
    {previewProof && <div className="cand-proof-lightbox" onClick={() => setPreviewProof(null)}>
      <div className="cand-proof-lightbox-inner" onClick={ev => ev.stopPropagation()}>
        <button type="button" className="cand-proof-lightbox-close" onClick={() => setPreviewProof(null)} aria-label="Close preview">×</button>
        <img src={`${ve}${previewProof.url}`} alt={previewProof.note || "Payment proof"} className="cand-proof-lightbox-img" />
        {previewProof.note && <p className="cand-proof-lightbox-note">{previewProof.note}</p>}
        <p className="cand-proof-lightbox-meta">Payment proof{previewProof.uploaded_at && <span> · {new Date(previewProof.uploaded_at).toLocaleDateString("en-IN", { day: "2-digit", month: "short", year: "numeric" })}</span>}</p>
      </div>
    </div>}
  </Fragment>;
}
