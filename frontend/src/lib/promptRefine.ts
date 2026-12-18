/** Request/UX helpers for the one-click "Improve prompt" action. */
import type { PromptRefineInput } from "../types";

/** The browser never waits longer than this for the optional Gemini call. */
export const REFINE_TIMEOUT_MS = 60_000;

/**
 * Build the refinement payload.  The default action sends only the prompt:
 * the server applies its built-in VLM rewrite instruction.  A user-supplied
 * custom instruction is optional and overrides only the user-side guidance.
 */
export function buildRefinePayload(prompt: string, customInstruction: string): PromptRefineInput {
  const cleanPrompt = prompt.trim();
  const instruction = customInstruction.trim();
  return instruction ? { prompt: cleanPrompt, instructions: instruction } : { prompt: cleanPrompt };
}

export function refineTimeoutError() {
  return {
    status: 504,
    code: "GEMINI_TIMEOUT",
    message:
      "Prompt improvement timed out. Your prompt is unchanged \u2014 you can still run the search or try again.",
  } as const;
}
