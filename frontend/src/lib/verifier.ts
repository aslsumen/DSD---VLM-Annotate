/**
 * Read-only copy for the deferred Verifier/adjudication role.
 *
 * The MVP stores each reviewer's verdict independently per (candidate, reviewer)
 * and consolidates exports by latest reviewed_at. The note is intentionally
 * architectural/read-only: no Verifier workflow or role switch exists yet.
 */
export const VERIFIER_NOTE_SHORT =
  "MVP export consolidates the latest saved verdict per candidate (reviewed_at, then annotation id). A future Verifier adjudication role plugs in at the export consolidator; no verifier UI or workflow is part of the MVP.";

export const VERIFIER_NOTE_TITLE = "Review consolidation · future Verifier extension point";

export const VERIFIER_DOC_PATH = "docs/FINAL_MVP_SCOPE_AND_FUTURE_WORK.md";
