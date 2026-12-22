import type { ApiError } from "./api";

export interface ReviewDraft {
  base: string | null;
  action?: "true_positive" | "false_positive" | "clear";
  conflict?: string;
  /** What startText / endText hold: seconds, or frame numbers (end = last included frame). */
  unit?: "seconds" | "frames";
  startText: string;
  endText: string;
  note: string;
}

type Listener = (key: string, failure?: ApiError) => void;

export class ReviewDrafts {
  private drafts = new Map<string, ReviewDraft>();
  private pending = new Map<string, { edited: boolean }>();
  private listeners = new Set<Listener>();

  subscribe(listener: Listener) {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  }

  beginMutation(key: string) {
    const session = this.pending;
    const generation = { edited: false };
    session.set(key, generation);
    let settled = false;
    return (reconcile = false, failure?: ApiError) => {
      if (settled || session !== this.pending) return false;
      settled = true;
      const current = session.get(key) === generation;
      if (current) session.delete(key);
      const ownsDraft = current && !generation.edited;
      // Even a superseded request can commit after its replacement failed.
      // Only a fresh read may reconcile that result with the newer draft.
      if ((ownsDraft && reconcile) || (!ownsDraft && !failure)) {
        for (const listener of this.listeners) listener(key, failure);
      }
      return ownsDraft;
    };
  }

  isSaving(key: string) {
    return this.pending.get(key)?.edited === false;
  }

  get(key: string) {
    return this.drafts.get(key);
  }

  // A read may see our own committed write before its response arrives.
  observe(key: string, etag: string | null) {
    const draft = this.get(key);
    if (draft && draft.base !== etag && !draft.conflict) {
      this.drafts.set(key, { ...draft, conflict: "This decision changed since you started editing. Your edits are still here." });
    }
  }

  set(key: string, draft: ReviewDraft) {
    const pending = this.pending.get(key);
    if (pending) pending.edited = true;
    this.drafts.set(key, draft);
  }

  delete(key: string) {
    const pending = this.pending.get(key);
    if (pending) pending.edited = true;
    this.drafts.delete(key);
  }

  clear() {
    this.pending = new Map();
    this.drafts.clear();
  }
}
