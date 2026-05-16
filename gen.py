"""LLM backend used by the controller.

This is a trimmed, self-contained version of the ``gen`` module the original
controller imported. It exposes a single entry point, :func:`llm_call`, which
talks either to the OpenAI API or to a local Ollama model.

Environment:
    API_KEY   OpenAI API key (required when ``model='openai'``).

Optional dependency:
    ``ollama`` is only imported when a local model is requested, so OpenAI-only
    users do not need it installed.
"""

import os

from dotenv import load_dotenv

load_dotenv()


class LLMError(RuntimeError):
    """Raised when an LLM call cannot be completed.

    The message is written so the user can immediately tell *what* failed
    (missing key, network, bad model name, ...) instead of getting a raw
    stack trace from a third-party SDK.
    """


def openai_llm_call(prompt: str) -> str:
    api_key = os.getenv("API_KEY")
    if not api_key:
        raise LLMError(
            "OpenAI API key not found. Set API_KEY in your environment or in a "
            ".env file (see .env.example)."
        )

    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover - import guard
        raise LLMError(
            "The 'openai' package is not installed. Run: pip install -r requirements.txt"
        ) from exc

    try:
        client = OpenAI(api_key=api_key)
        response = client.chat.completions.create(
            model="gpt-4o",
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
            max_tokens=4096,
            top_p=1,
        )
    except Exception as exc:  # noqa: BLE001 - surface any SDK/network error clearly
        raise LLMError(f"OpenAI request failed: {exc}") from exc

    content = response.choices[0].message.content
    if not content or not content.strip():
        raise LLMError("OpenAI returned an empty response.")
    return content


def local_llm_call(prompt: str, model: str) -> str:
    try:
        import ollama
    except ImportError as exc:  # pragma: no cover - import guard
        raise LLMError(
            f"Local model '{model}' requested but the 'ollama' package is not "
            "installed. Run: pip install ollama"
        ) from exc

    if model.startswith("gemma3"):
        options = {"temperature": 0.6, "top_p": 0.95, "top_k": 64}
    elif model.startswith("llama3.3"):
        options = {"temperature": 0.6}
    elif model.startswith("deepseek-r1"):
        options = {"temperature": 0.6}
    else:
        options = {"temperature": 0.3}

    try:
        response = ollama.chat(
            messages=[{"role": "user", "content": prompt}],
            model=model,
            options=options,
        )
    except Exception as exc:  # noqa: BLE001 - surface ollama errors clearly
        raise LLMError(
            f"Local model '{model}' failed (is the Ollama server running and the "
            f"model pulled?): {exc}"
        ) from exc

    content = response.message.content
    if not content or not content.strip():
        raise LLMError(f"Local model '{model}' returned an empty response.")
    return content


def llm_call(prompt: str, model: str = "openai") -> str:
    """Dispatch a prompt to OpenAI (``model='openai'``) or a local Ollama model."""
    if model == "openai":
        return openai_llm_call(prompt)
    return local_llm_call(prompt, model)
