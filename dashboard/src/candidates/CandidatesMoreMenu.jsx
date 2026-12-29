import React from "react";
import { ActionMenu } from "../components/ui/ActionMenu.jsx";

/**
 * The ••• button on the Candidates toolbar (owner's mockup, 25 Nov): the
 * less-used page actions -- Download active CSV and, for admins, Total
 * expenditure -- in one small menu, so the toolbar keeps Filters, Sort and
 * Active on one line. Each item keeps the action's own name and runs it
 * exactly as its old button did.
 */
export function CandidatesMoreMenu({ items }) {
  return <ActionMenu items={items} label="More actions" iconSize={18} iconClassName="cand-bar__more-icon" />;
}
