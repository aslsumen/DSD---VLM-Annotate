import { describe, expect, it } from "vitest";

import { ApiError } from "./api";
import {
  EXPORT_FORMATS,
  EXPORT_FORMAT_LABEL,
  exportContents,
  exportCreateError,
  exportFormatHint,
} from "./exportFormats";

describe("export format selector", () => {
  it("keeps OpenLABEL as the default and offers the two optional standard formats", () => {
    expect(EXPORT_FORMATS.map((option) => option.value)).toEqual([
      "openlabel",
      "activitynet",
      "thumos",
    ]);
    expect(EXPORT_FORMATS[0]?.label).toContain("OpenLABEL 1.0.0");
    expect(EXPORT_FORMATS[0]?.label).toContain("default");
    expect(exportFormatHint("activitynet")).toContain("activitynet.json");
    expect(exportFormatHint("thumos")).toContain("thumos.csv");
    expect(EXPORT_FORMAT_LABEL.zip).toBe("OpenLABEL bundle");
    expect(EXPORT_FORMAT_LABEL.activitynet).toBe("ActivityNet JSON");
    expect(EXPORT_FORMAT_LABEL.thumos).toBe("THUMOS CSV");
  });
});

describe("export contents (EXP-2)", () => {
  it("lists what an export holds besides the accepted candidates", () => {
    expect(exportContents({ include_rejected: false, include_unreviewed: false })).toEqual([]);
    expect(exportContents({ include_rejected: true, include_unreviewed: false })).toEqual([
      "with rejected as negatives",
    ]);
    expect(exportContents({ include_rejected: true, include_unreviewed: true })).toEqual([
      "with rejected as negatives",
      "with unreviewed",
    ]);
  });

  it("names the box to tick when an export would be empty", () => {
    const allRejected = exportCreateError(new ApiError(409, "NO_ACCEPTED_CANDIDATES", "raw"));
    expect(allRejected.code).toBe("NO_ACCEPTED_CANDIDATES");
    expect(allRejected.message).toContain("Include rejected candidates as negatives");
    expect(exportCreateError(new ApiError(409, "NO_REVIEWED_CANDIDATES", "raw")).message).toContain(
      "Include unreviewed candidates",
    );
    const other = new ApiError(500, "INTERNAL_ERROR", "Server failed");
    expect(exportCreateError(other)).toBe(other);
  });
});
