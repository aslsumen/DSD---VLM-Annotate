/** User-facing label for the test adapter. */
export const MOCK_ADAPTER_LABEL = "Mock (test)";

/** Exact descriptive line written by the backend export README (pipeline.py). */
export const MOCK_EXPORT_NOTICE =
  "MOCK items: random synthetic intervals for UI/workflow testing — not real AI detection.";

/** Concise inline disclosure shown on search setup and status views when mock is active. */
export const MOCK_ADAPTER_DISCLOSURE =
  "Generates synthetic placeholder intervals for workflow testing without analysing video.";

export function isMockAdapter(name: string | null | undefined): boolean {
  return name === "mock";
}

export function adapterDisplayName(name: string | null | undefined): string {
  if (!name) return "—";
  if (isMockAdapter(name)) return "Mock (test)";
  if (name === "videojev") return "VideoJev-4B";
  if (name === "gemini") return "Gemini";
  return name;
}

export function adapterOptionLabel(name: string, version: string): string {
  if (isMockAdapter(name)) return MOCK_ADAPTER_LABEL;
  if (name === "videojev") {
    const clean =
      !version || version === "videojev-4b-unavailable"
        ? ""
        : version.replace(/^videojev-4b-/, "");
    return clean ? `VideoJev-4B \u00b7 ${clean}` : "VideoJev-4B";
  }
  if (name === "gemini") {
    const clean = version.startsWith("gemini-gemini-")
      ? version.slice("gemini-".length)
      : version;
    return clean ? `Gemini \u00b7 ${clean}` : "Gemini";
  }
  return version ? `${name} \u00b7 ${version}` : name;
}
