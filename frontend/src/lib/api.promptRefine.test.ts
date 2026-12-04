import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "./api";

function mockResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    redirected: false,
    text: async () => JSON.stringify(body),
  } as Response;
}

describe("api.refinePrompt", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("posts the prompt and instructions to the backend", async () => {
    const fetchMock = vi.fn(async () =>
      mockResponse({
        refined_prompt: "A person opens the door with their right hand.",
        improvements: ["one visible action"],
        suggestions: [],
        model: "test-model",
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const result = await api.refinePrompt({
      prompt: "person opens door",
      instructions: "make it visual",
    });

    expect(result.refined_prompt).toContain("right hand");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, options] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v1/prompts/refine");
    expect(options.method).toBe("POST");
    expect(JSON.parse(String(options.body))).toEqual({
      prompt: "person opens door",
      instructions: "make it visual",
    });
  });
});
