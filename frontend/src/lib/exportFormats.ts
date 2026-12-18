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
    hint: "manifest.json, labels.csv, openlabel.json and clips cut at each final interval.",
  },
  {
    value: "activitynet",
    label: "OpenLABEL bundle + ActivityNet-style JSON",
    hint: "Adds activitynet.json with one localization annotation per candidate (canonical label + prompt).",
  },
  {
    value: "thumos",
    label: "OpenLABEL bundle + THUMOS-style CSV",
    hint: "Adds thumos.csv with a flat video/label/start/end/score table (canonical label + prompt).",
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
