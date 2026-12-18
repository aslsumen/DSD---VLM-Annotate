import { describe, expect, it } from "vitest";

import type { Job, JobStageLive, JobStages } from "../types";
import { buildStageRows, etaSeconds, formatClock, secondsBetween, stageHeadline } from "./stages";

const NOW = "2026-12-18T10:20:00+00:00";

function live(overrides: Partial<JobStageLive> = {}): JobStageLive {
  return {
    stage: "scanning",
    started_at: "2026-12-18T10:08:40+00:00", // 11:20 before NOW
    total: 149,
    done: 112,
    processed: 112,
    skipped: 0,
    failed: 0,
    cut_s: 65,
    model_s: 615,
    cache_hits: 0,
    oom_retries: 0,
    pass: 0,
    query_index: 0,
    query_count: 1,
    ...overrides,
  };
}

function job(stages: Partial<JobStages>, status: Job["status"] = "running", serverNow = NOW) {
  return {
    status,
    server_now: serverNow,
    stages: {
      v: 1,
      attempt: 1,
      resumed: false,
      plan: ["queued", "preparing", "scanning", "refining", "finalizing", "clips"],
      live: null,
      summary: {},
      ...stages,
    },
  } satisfies Pick<Job, "status" | "stages" | "server_now">;
}

const FINISHED = {
  queued: { status: "done", seconds: 12 },
  preparing: { status: "done", seconds: 35 },
} as const;

describe("formatClock", () => {
  it("renders m:ss and h:mm:ss", () => {
    expect(formatClock(0)).toBe("0:00");
    expect(formatClock(220)).toBe("3:40");
    expect(formatClock(3725)).toBe("1:02:05");
    expect(formatClock(null)).toBe("—");
    expect(formatClock(Number.NaN)).toBe("—");
  });
});

describe("secondsBetween", () => {
  it("is null for missing or bad input and never negative", () => {
    expect(secondsBetween(null, NOW)).toBeNull();
    expect(secondsBetween("nope", NOW)).toBeNull();
    expect(secondsBetween(NOW, "2026-12-18T10:19:00+00:00")).toBe(0);
  });
});

describe("etaSeconds", () => {
  it("scan: remaining windows times the cut + model time per processed window", () => {
    // (65 + 615) / 112 = 6.07 s per window, 37 windows left
    expect(etaSeconds(live(), 680)).toBeCloseTo((37 * 680) / 112, 5);
  });

  it("needs three processed units", () => {
    expect(etaSeconds(live({ processed: 2, done: 2 }), 30)).toBeNull();
    expect(etaSeconds(live({ processed: 3, done: 3, cut_s: 3, model_s: 27 }), 30)).toBeCloseTo(146 * 10, 5);
  });

  it("resume: replayed windows do not make the rate look fast", () => {
    // 100 windows replayed (skipped) plus 10 scored in 100 s: rate comes from the 10, not from 110
    const resumed = live({ done: 110, processed: 10, skipped: 100, cut_s: 10, model_s: 90 });
    expect(etaSeconds(resumed, 100)).toBeCloseTo(39 * 10, 5);
  });

  it("has no ETA for refine, finished stages, zero totals or one-window videos", () => {
    expect(etaSeconds(live({ stage: "refining", pass: 2 }), 100)).toBeNull();
    expect(etaSeconds(live({ done: 149 }), 100)).toBeNull();
    expect(etaSeconds(live({ total: 0, done: 0, processed: 0 }), 100)).toBeNull();
    expect(etaSeconds(live({ total: 1, done: 0, processed: 0 }), 5)).toBeNull();
  });

  it("clips: elapsed per finished clip", () => {
    const clips = live({ stage: "clips", total: 10, done: 4, processed: 4, cut_s: 0, model_s: 0 });
    expect(etaSeconds(clips, 8)).toBeCloseTo(12, 5);
    expect(etaSeconds({ ...clips, done: 2 }, 8)).toBeNull();
    expect(etaSeconds(clips, null)).toBeNull();
  });
});

describe("buildStageRows", () => {
  it("shows finished, running and pending stages with elapsed measured against server_now", () => {
    const rows = buildStageRows(job({ summary: { ...FINISHED }, live: live() }));
    expect(rows.map((r) => [r.key, r.state])).toEqual([
      ["queued", "done"],
      ["preparing", "done"],
      ["scanning", "running"],
      ["refining", "pending"],
      ["finalizing", "pending"],
      ["clips", "pending"],
    ]);
    const scan = rows[2];
    expect(scan.seconds).toBe(680); // 11:20 on the server clock
    expect(scan.text).toBe("windows 112 / 149");
    expect(scan.split).toBe("cutting 1:05 · model (incl. decoding) 10:15");
    expect(scan.etaSeconds).not.toBeNull();
    expect(rows[3].etaSeconds).toBeNull();
    expect(rows[3].text).toContain("no ETA");
  });

  it("is not skewed by the browser clock: only server_now matters", () => {
    const a = buildStageRows(job({ live: live() }, "running", NOW))[2].seconds;
    const b = buildStageRows(job({ live: live() }, "running", "2026-12-18T10:30:00+00:00"))[2].seconds;
    expect((b ?? 0) - (a ?? 0)).toBe(600);
  });

  it("shows refine as a pass number without ETA, with the prompt index when there are several", () => {
    const row = buildStageRows(
      job({ live: live({ stage: "refining", pass: 3, total: 12, done: 5, query_count: 2, query_index: 1 }) }),
    )[3];
    expect(row.text).toBe("pass 3 · prompt 2 / 2 · windows 5 / 12");
    expect(row.etaSeconds).toBeNull();
  });

  it("shows stages with nothing to do as skipped, never dividing by zero", () => {
    const rows = buildStageRows(
      job(
        { summary: { ...FINISHED, scanning: { status: "done", seconds: 5, total: 1, processed: 1 }, refining: { status: "empty", seconds: 0 }, clips: { status: "empty", seconds: 0 } } },
        "succeeded",
      ),
    );
    expect(rows.find((r) => r.key === "refining")).toMatchObject({ state: "skipped", seconds: null, text: "skipped (nothing to do)" });
    expect(rows.find((r) => r.key === "clips")?.state).toBe("skipped");
    expect(rows.find((r) => r.key === "scanning")?.text).toBe("windows 1 / 1");
  });

  it("counts permanent failures apart from done windows and shows resumed ones", () => {
    const rows = buildStageRows(
      job({ live: live({ done: 20, processed: 15, skipped: 5, failed: 2 }) }),
    );
    expect(rows[2].failed).toBe(2);
    expect(rows[2].text).toBe("windows 20 / 149");
    expect(rows[2].note).toBe("5 resumed");
    const finished = buildStageRows(
      job({ summary: { scanning: { status: "done", seconds: 90, total: 10, processed: 8, skipped: 2, failed: 1, cut_s: 3, model_s: 70 } } }, "succeeded"),
    );
    expect(finished[2]).toMatchObject({ failed: 1, text: "windows 10 / 10", seconds: 90 });
  });

  it("never shows a live stage unless the job is running", () => {
    for (const status of ["queued", "succeeded", "failed", "canceled"] as const) {
      const rows = buildStageRows(job({ live: live() }, status));
      expect(rows.some((r) => r.state === "running")).toBe(false);
    }
  });

  it("keeps interrupted stages visible and returns nothing for jobs without stage detail", () => {
    const rows = buildStageRows(job({ summary: { scanning: { status: "interrupted", seconds: 40, processed: 5 } } }, "queued"));
    expect(rows[2].state).toBe("interrupted");
    expect(buildStageRows({ status: "running", stages: null, server_now: NOW })).toEqual([]);
    expect(buildStageRows({ status: "running" })).toEqual([]);
  });

  it("falls back to the default plan when the record has none", () => {
    expect(buildStageRows(job({ plan: [] })).map((r) => r.key)).toEqual(["queued", "preparing", "scanning", "refining", "finalizing", "clips"]);
  });
});

describe("stageHeadline", () => {
  it("summarises the running stage with ETA when it is known", () => {
    const text = stageHeadline(job({ live: live() }));
    expect(text).toMatch(/^Scanning · windows 112 \/ 149 · ~\d+:\d\d left$/);
  });

  it("is null when nothing is running", () => {
    expect(stageHeadline(job({}, "succeeded"))).toBeNull();
  });
});
