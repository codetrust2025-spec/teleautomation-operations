// Candidates page toolbar (owner, 24 Nov): three controls at most.
// Search, one Filters button that opens a popup holding every filter (type,
// referrer, month, stage, pending only) with Apply and Reset and a count of
// the filters in use, and Sort. The page's actions sit on their own line.
// Every control is the shared one (components/ui/Filters.jsx, 16 Dec 2026);
// on a phone Filters opens the shared sheet, which holds Sort too.
import React, { useEffect, useRef, useState } from "react";
import { ResetFilters } from "../components/ui/ResetFilters.jsx";
import { FilterButton, FilterField, FilterPanel, FilterSearch, FilterSelect, FilterSheet, FilterSheetSection, SortSelect } from "../components/ui/Filters.jsx";
import { useMobilePage } from "../components/mobile/MobilePage.jsx";
import { PHONE_QUERY, useMediaQuery } from "../utils/useMediaQuery.js";

export const SORT_OPTIONS = [
  { value: "newest", label: "Newest first" },
  { value: "oldest", label: "Oldest first" },
  { value: "name", label: "Name A–Z" },
  { value: "balance", label: "Balance due" },
  { value: "paid", label: "Amount paid" },
];

const rowDate = (row) => String(row.logged_date || row.date || "");
const num = (value) => Number(value) || 0;

// The table's order. Newest first is the order the page always had.
export function sortCandidates(rows, sort = "newest") {
  const list = (rows || []).slice();
  const newest = (a, b) => rowDate(b).localeCompare(rowDate(a));
  const byName = (a, b) => String(a.name || "").localeCompare(String(b.name || ""), "en", { sensitivity: "base" });
  if (sort === "oldest") return list.sort((a, b) => rowDate(a).localeCompare(rowDate(b)) || byName(a, b));
  if (sort === "name") return list.sort((a, b) => byName(a, b) || newest(a, b));
  if (sort === "balance") return list.sort((a, b) => num(b.balance_due) - num(a.balance_due) || newest(a, b));
  if (sort === "paid") return list.sort((a, b) => num(b.payment) - num(a.payment) || newest(a, b));
  return list.sort(newest);
}

// How many filters differ from the page's defaults. The referrer counts only
// where it can be changed (an admin's view; a handler is held to their own).
export function countActiveFilters(filters, defaults, { showReference = true } = {}) {
  let count = 0;
  if (filters.service !== defaults.service) count += 1;
  if (showReference && filters.reference !== defaults.reference) count += 1;
  if (filters.month !== defaults.month) count += 1;
  if (filters.stage !== defaults.stage) count += 1;
  if (Boolean(filters.pending) !== Boolean(defaults.pending)) count += 1;
  if ((filters.designation ?? "all") !== (defaults.designation ?? "all")) count += 1;
  return count;
}

const SERVICE_OPTIONS = [
  { value: "all", label: "All types" },
  { value: "profile_service", label: "Profile" },
  { value: "round_wise", label: "Round-wise" },
];

export function CandidatesFilterBar({
  search,
  onSearch,
  filters,
  defaults,
  onApply,
  sort,
  onSort,
  monthOptions,
  stageOptions,
  referenceOptions,
  showReference,
  pendingCount = 0,
  summary,
  filterReset,
  // More fields for the popup, rendered only while it is open:
  // ({ field }) => elements, `field` being this bar's own select builder.
  renderExtraFields = null,
  children,
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState(filters);
  const wrapRef = useRef(null);
  const firstRef = useRef(null);
  const buttonRef = useRef(null);
  const active = countActiveFilters(filters, defaults, { showReference });
  const draftActive = countActiveFilters(draft, defaults, { showReference });

  const openPopup = () => {
    setDraft(filters);
    setOpen(true);
  };
  const close = (refocus = true) => {
    setOpen(false);
    if (refocus) buttonRef.current?.focus();
  };
  const apply = () => {
    onApply(draft);
    close();
  };
  // The popup's Reset is the page's Reset Filters (shared): search and every
  // filter back to the defaults, and the draft with them. Sort is kept.
  const popupReset = filterReset && {
    active: filterReset.active || draftActive > 0,
    count: filterReset.count,
    reset: () => {
      setDraft(defaults);
      filterReset.reset();
    },
  };

  const phone = useMediaQuery(PHONE_QUERY);
  useEffect(() => {
    // The phone's sheet handles its own focus, Escape and backdrop.
    if (!open || phone) return undefined;
    // The panel is already under the button (placed before paint); focusing
    // its first field must not scroll the page.
    firstRef.current?.focus({ preventScroll: true });
    const onKey = (event) => {
      if (event.key === "Escape") close();
    };
    const onDown = (event) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target)) close(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onDown);
    document.addEventListener("touchstart", onDown, { passive: true });
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("touchstart", onDown);
    };
  }, [open, phone]);

  const set = (key) => (event) => {
    const value = event.target.type === "checkbox" ? event.target.checked : event.target.value;
    setDraft((current) => ({ ...current, [key]: value }));
  };
  const field = (key, label, aria, options, ref) => (
    <FilterField label={label} className="cand-filter-field">
      <FilterSelect
        selectRef={ref}
        label={aria}
        value={draft[key]}
        options={options}
        active={draft[key] !== defaults[key]}
        onChange={(value) => setDraft((current) => ({ ...current, [key]: value }))}
      />
    </FilterField>
  );
  const fields = (
    <>
      {field("service", "Type", "Filter by service type", SERVICE_OPTIONS, firstRef)}
      {showReference && field("reference", "Referrer", "Filter by handler / reference", referenceOptions)}
      {field("month", "Month", "Filter by month", monthOptions)}
      {field("stage", "Stage", "Filter by stage", stageOptions)}
      {renderExtraFields && renderExtraFields({ field })}
      <label className={`cand-filter-check${draft.pending ? " cand-filter-check--on" : ""}`}>
        <input type="checkbox" checked={Boolean(draft.pending)} onChange={set("pending")} />
        <span>Pending payments only</span>
        {pendingCount > 0 && <span className="cand-toggle-badge">{pendingCount}</span>}
      </label>
    </>
  );
  const sortSelect = (
    <SortSelect className="cand-bar__sort" label="Sort candidates" value={sort} options={SORT_OPTIONS} onChange={onSort} />
  );

  // Phones (11 Dec 2026): the header's search action (SearchAction) is this
  // same search, so the page draws no box of its own there.
  useMobilePage({ search: { value: search, onChange: onSearch, placeholder: "Search name, tech, reference, phone…", label: "Search candidates" } });
  return (
    <div className="cand-bar" role="region" aria-label="Candidate filters">
      <div className="cand-bar__controls" ref={wrapRef}>
        {!phone && (
          <FilterSearch
            className="cand-bar__search"
            placeholder="Search name, tech, reference, phone…"
            label="Search candidates"
            value={search}
            onChange={onSearch}
          />
        )}
        <FilterButton
          ref={buttonRef}
          className="cand-bar__filters"
          label={phone ? "Filters and sort" : "Filters"}
          count={active}
          open={open}
          aria-haspopup="dialog"
          aria-expanded={open}
          onClick={() => (open ? close() : openPopup())}
        />
        {filterReset && !phone && <ResetFilters filters={filterReset} className="ui-filter-bar__reset cand-reset" iconSize={14} />}
        {!phone && sortSelect}
        {open && !phone && (
          <>
            <div className="cand-filter-backdrop" aria-hidden="true" onClick={() => close(false)} />
            {/* Under the Filters button, inside the viewport (shared). */}
            <FilterPanel anchorRef={buttonRef} align="start" className="cand-filter-pop" label="Filters" onApply={apply} applyCount={draftActive} reset={popupReset}>
              {fields}
            </FilterPanel>
          </>
        )}
      </div>
      {phone && (
        <FilterSheet open={open} onClose={() => close()} filters={popupReset} applyCount={draftActive} onApply={apply}>
          <FilterSheetSection title="Filters"><div className="ui-filter-sheet__fields">{fields}</div></FilterSheetSection>
          <FilterSheetSection title="Sort"><div className="ui-filter-sheet__fields">{sortSelect}</div></FilterSheetSection>
        </FilterSheet>
      )}
      {children && <div className="cand-bar__actions">{children}</div>}
      {summary && <p className="cand-bar__summary" aria-live="polite">{summary}</p>}
    </div>
  );
}
