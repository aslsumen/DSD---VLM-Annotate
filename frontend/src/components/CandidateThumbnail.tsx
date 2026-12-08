import { useEffect, useRef, useState } from "react";

import type { ThumbnailStore } from "../lib/thumbnails";
import type { Candidate } from "../types";

/** List picture of a candidate; the time label stays as the fallback (QA-002). */
export function CandidateThumbnail({
  candidate,
  store,
  label,
}: {
  candidate: Candidate;
  store: ThumbnailStore;
  label: string;
}) {
  const element = useRef<HTMLSpanElement>(null);
  const [visible, setVisible] = useState(false);
  const [url, setUrl] = useState(() => store.peek(candidate.id));
  const available = candidate.clip_status === "ready";

  useEffect(() => {
    if (!element.current || typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const observer = new IntersectionObserver((entries) => setVisible(entries[entries.length - 1].isIntersecting), {
      rootMargin: "120px",
    });
    observer.observe(element.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!available || !visible || url !== undefined) return;
    const controller = new AbortController();
    store.load(candidate, controller.signal).then(
      (result) => {
        if (!controller.signal.aborted) setUrl(result);
      },
      () => undefined,
    );
    return () => controller.abort();
    // A candidate's proposal and clip never change under the same id.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [candidate.id, available, visible, url, store]);

  const picture = available ? url : null;
  return (
    <span
      ref={element}
      className="cand__thumb"
      aria-hidden="true"
      data-thumb={picture ? "ready" : picture === null ? "fallback" : "loading"}
    >
      {picture ? <img src={picture} alt="" /> : null}
      <span className="cand__time">{label}</span>
    </span>
  );
}
