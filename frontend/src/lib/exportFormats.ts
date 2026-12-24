import type { DatasetExport } from "../types";

export type ExportFormat = DatasetExport["format"];

export interface ExportFormatOption {
  value: ExportFormat;
  label: string;
  hint: string;
}

/** Selector order: OpenLABEL 1.0.0 remains the primary/default export. */
export const EXPORT_FORMATS: ExportFormatOption[] = [
  {
    value: "openlabel",
    label: "OpenLABEL 1.0.0 bundle (default)",
    hint: "A ZIP with manifest.json, labels.csv, openlabel.json and one clip per candidate at its final interval when it can be cut. Missing clips are marked failed in manifest.json.",
  },
  {
    value: "activitynet",
    label: "OpenLABEL bundle + ActivityNet-style JSON",
    hint: "Also includes activitynet.json with one localization record per candidate (label and prompt).",
  },
  {
    value: "thumos",
    label: "OpenLABEL bundle + THUMOS-style CSV",
    hint: "Also includes thumos.csv: a flat table of video, label, start, end and score.",
  },
];

export const EXPORT_FORMAT_LABEL: Record<ExportFormat, string> = {
  zip: "OpenLABEL bundle",
  openlabel: "OpenLABEL bundle",
  activitynet: "ActivityNet JSON",
  thumos: "THUMOS CSV",
};

export function exportFormatHint(format: ExportFormat): string {
  return EXPORT_FORMATS.find((option) => option.value === format)?.hint ?? "";
}
