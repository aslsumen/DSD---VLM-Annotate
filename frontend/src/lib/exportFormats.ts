import { ApiError } from "./api";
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

/** What an export contains besides the accepted candidates, for the export list. */
export function exportContents(item: Pick<DatasetExport, "include_rejected" | "include_unreviewed">): string[] {
  const extra: string[] = [];
  if (item.include_rejected) extra.push("with rejected as negatives");
  if (item.include_unreviewed) extra.push("with unreviewed");
  return extra;
}

/** Export refusals in the words of the export form, so the person knows which box to tick. */
export function exportCreateError(error: ApiError): ApiError {
  const message: Record<string, string> = {
    NO_ACCEPTED_CANDIDATES:
      "Every reviewed candidate of this dataset was rejected, so the export would be empty. Tick “Include rejected candidates as negatives” to export them, or accept some first.",
    NO_REVIEWED_CANDIDATES:
      "No candidate of this dataset has been reviewed yet. Review some first, or tick “Include unreviewed candidates”.",
  };
  return error.code in message ? new ApiError(error.status, error.code, message[error.code], error.details) : error;
}
