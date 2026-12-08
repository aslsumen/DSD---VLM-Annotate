"""Prompt refinement: parsing, configuration errors and the HTTP contract."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from app.config import Settings
from app.services.prompt_refinement import (
    SYSTEM_PROMPT,
    PromptRefineError,
    RefinedPrompt,
    build_user_prompt,
    parse_refinement,
    refine_prompt,
)


def test_system_prompt_requires_semantic_fidelity_and_suggests_only_enrichments() -> None:
    lowered = SYSTEM_PROMPT.casefold()
    assert "semantic fidelity" in lowered
    assert "never add" in lowered
    assert "suggestions" in lowered
    assert "do not turn" in lowered
    prompt = build_user_prompt("Una persona apre una porta", "non inventare dettagli")
    assert "Una persona apre una porta" in prompt
    assert "refined_prompt must contain no detail" in prompt


def test_parse_refinement_accepts_fenced_json_and_lists() -> None:
    text = """```json
    {
      "refined_prompt": "A person opens the door with their right hand.",
      "improvements": ["one visible action", "added the hand/object relation"],
      "suggestions": ["Try the left hand if that is the target."]
    }
    ```"""
    result = parse_refinement(text, model="test-model")
    assert result.refined_prompt == "A person opens the door with their right hand."
    assert result.improvements == ["one visible action", "added the hand/object relation"]
    assert result.suggestions == ["Try the left hand if that is the target."]
    assert result.model == "test-model"


def test_parse_refinement_rejects_missing_prompt() -> None:
    with pytest.raises(PromptRefineError) as error:
        parse_refinement('{"improvements": ["x"]}')
    assert error.value.code == "GEMINI_INVALID_RESPONSE"
    assert error.value.status_code == 502


def test_refine_without_api_key_is_a_clear_503() -> None:
    settings = SimpleNamespace(
        gemini_api_key=None,
        gemini_model="test-model",
        gemini_refine_timeout_seconds=5.0,
    )
    with pytest.raises(PromptRefineError) as error:
        refine_prompt("a person opens a door", None, settings)
    assert error.value.status_code == 503
    assert error.value.code == "GEMINI_NOT_CONFIGURED"


def test_refine_endpoint_returns_the_contract(client, monkeypatch) -> None:
    from app.api import prompts as prompts_api

    seen: dict[str, object] = {}

    def fake_refine(prompt: str, instructions: str | None, settings: object) -> RefinedPrompt:
        seen.update({"prompt": prompt, "instructions": instructions})
        return RefinedPrompt(
            refined_prompt="A person opens a door with their right hand.",
            improvements=["one atomic visible action"],
            suggestions=["Name the hand explicitly if it matters."],
            model="fake-model",
        )

    monkeypatch.setattr(prompts_api, "refine_prompt", fake_refine)
    response = client.post(
        "/api/v1/prompts/refine",
        json={"prompt": "person opens door", "instructions": "make it visual"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["refined_prompt"].startswith("A person opens a door")
    assert body["improvements"] == ["one atomic visible action"]
    assert body["suggestions"]
    assert body["model"] == "fake-model"
    assert seen == {"prompt": "person opens door", "instructions": "make it visual"}


def test_refine_endpoint_maps_provider_errors(client, monkeypatch) -> None:
    from app.api import prompts as prompts_api

    def timeout(*_args, **_kwargs):
        raise PromptRefineError(504, "GEMINI_TIMEOUT", "Gemini did not answer in time.")

    monkeypatch.setattr(prompts_api, "refine_prompt", timeout)
    response = client.post("/api/v1/prompts/refine", json={"prompt": "person opens door"})
    assert response.status_code == 504
    assert response.json()["code"] == "GEMINI_TIMEOUT"


def test_refine_endpoint_validates_short_prompt(client) -> None:
    response = client.post("/api/v1/prompts/refine", json={"prompt": "x"})
    assert response.status_code == 422
    assert response.json()["code"] == "VALIDATION_ERROR"


_TRANSIENT_GEMINI_ERRORS = {
    "GEMINI_TIMEOUT",
    "GEMINI_RATE_LIMITED",
    "GEMINI_UNAVAILABLE",
    "GEMINI_REQUEST_FAILED",
}


def _live_refine(prompt: str, instructions: str | None):
    """Live calls are useful locally but must not fail CI on provider demand spikes."""
    try:
        return refine_prompt(prompt, instructions, Settings())
    except PromptRefineError as exc:
        if exc.code in _TRANSIENT_GEMINI_ERRORS:
            pytest.skip(f"Gemini live service unavailable ({exc.code})")
        raise


@pytest.mark.skipif(
    not Settings().gemini_api_key,
    reason="live Gemini refinement needs GEMINI_API_KEY in .env or the environment",
)
def test_live_gemini_refinement_contract() -> None:
    result = _live_refine(
        "a person opens a door",
        "make the movement visual and name the object",
    )
    assert isinstance(result.refined_prompt, str) and len(result.refined_prompt) >= 3
    assert isinstance(result.improvements, list)
    assert isinstance(result.suggestions, list)


@pytest.mark.skipif(
    not Settings().gemini_api_key,
    reason="live Gemini refinement needs GEMINI_API_KEY in .env or the environment",
)
@pytest.mark.parametrize(
    ("prompt", "language_markers"),
    [
        ("A person opens a door.", ("person", "door")),
        ("Una persona abre una puerta.", ("persona", "puerta")),
        ("Una persona apre una porta.", ("persona", "porta")),
    ],
)
def test_live_refinement_is_faithful_and_keeps_language(
    prompt: str, language_markers: tuple[str, ...]
) -> None:
    result = _live_refine(prompt, "Do not invent details.")
    refined = result.refined_prompt.casefold()
    assert any(marker in refined for marker in language_markers), result.refined_prompt
    invented = {
        "pomo",
        "maniglia",
        "knob",
        "handle",
        "fully open",
        "entirely",
        "completely open",
        "completamente",
    }
    assert not any(term in refined for term in invented), result.refined_prompt
