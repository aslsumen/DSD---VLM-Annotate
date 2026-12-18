import { describe, expect, it } from "vitest";

import {
  EXPORT_FORMATS,
  EXPORT_FORMAT_LABEL,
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
