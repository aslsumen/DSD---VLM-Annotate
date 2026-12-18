/**
 * The user-facing label for the deterministic test adapter.
 *
 * The mock adapter is deliberately useful for exercising upload, queue,
 * review and export workflows without a GPU, but its intervals are random
 * synthetic placeholders.  Every surface that selects or displays mock
 * output must say so unambiguously; a yellow notice alone is easy to miss
 * in screenshots or an exported artefact.
 */
export const MOCK_ADAPTER_LABEL =
  "Mock adapter (random synthetic intervals for UI/workflow testing \u2014 not real AI detection)";

export function isMockAdapter(name: string | null | undefined): boolean {
  return name === "mock";
}

export function adapterOptionLabel(name: string, version: string): string {
  if (isMockAdapter(name)) return MOCK_ADAPTER_LABEL;
  return version ? `${name} \u00b7 ${version}` : name;
}
