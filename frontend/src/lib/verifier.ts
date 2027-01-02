/**
 * Read-only copy explaining how review decisions are consolidated on export.
 *
 * The MVP stores each reviewer's verdict independently per (candidate, reviewer)
 * and consolidates exports by latest reviewed_at. Multi-reviewer adjudication is
 * deliberately deferred: no adjudication workflow or role exists in this release.
 */
export const VERIFIER_NOTE_SHORT =
  "Each candidate is exported once, with its latest saved decision. If several people reviewed it, only the most recent decision is exported.";

export const VERIFIER_NOTE_TITLE = "How review decisions are exported";

export const VERIFIER_DOC_PATH = "docs/FINAL_MVP_SCOPE_AND_FUTURE_WORK.md";
