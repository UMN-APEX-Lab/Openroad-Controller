"""LLM backend used by the controller.

This is a trimmed, self-contained version of the ``gen`` module the original
controller imported. It exposes a single entry point, :func:`llm_call`, which
talks to one of three backends:

* a **vLLM** server (OpenAI-compatible API) -- used automatically whenever
  ``VLLM_BASE_URL`` is set and non-empty,
* the **OpenAI** API -- used when no vLLM endpoint is configured,
* a local **Ollama** model -- used when an explicit non-``openai`` model name
  is passed.

Environment:
    API_KEY         OpenAI API key (required for the OpenAI backend).
    VLLM_BASE_URL   vLLM OpenAI-compatible base URL, e.g.
                    ``http://localhost:8000/v1``. If empty/unset, OpenAI is
                    used instead.
    VLLM_MODEL      Model name served by vLLM (required when VLLM_BASE_URL is
                    set), e.g. ``meta-llama/Llama-3.1-8B-Instruct``.
    VLLM_API_KEY    Optional token if the vLLM server was started with
                    ``--api-key``. Defaults to ``EMPTY`` (vLLM's convention).

Optional dependency:
    ``ollama`` is only imported when a local model is requested, so users on
    OpenAI or vLLM do not need it installed.
"""

import os

from dotenv import load_dotenv

load_dotenv()


class LLMError(RuntimeError):
    """Raised when an LLM call cannot be completed.

    The message is written so the user can immediately tell *what* failed
    (missing key, unreachable vLLM server, bad model name, ...) instead of
    getting a raw stack trace from a third-party SDK.
    """


def vllm_base_url() -> str | None:
    """Return the configured vLLM base URL, or None if not set.

    A blank/whitespace-only value counts as "not set" so that leaving the
    line empty in ``.env`` transparently falls back to OpenAI, exactly as
    requested.
    """
    url = (os.getenv("VLLM_BASE_URL") or "").strip()
    return url or None


def _openai_compatible_call(prompt: str, *, base_url: str | None,
                            api_key: str, model: str, label: str) -> str:
    """Shared OpenAI-protocol request used by both OpenAI and vLLM.

    vLLM speaks the OpenAI chat API, so the only differences are the
    ``base_url`` (None = api.openai.com) and the model name.
    """
    try:
        from openai import OpenAI
    except ImportError as exc:  # pragma: no cover - import guard
        raise LLMError(
            "The 'openai' package is not installed. Run: pip install -r "
            "requirements.txt"
        ) from exc

    try:
        client = OpenAI(api_key=api_key, base_url=base_url)
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.7,
            max_tokens=4096,
            top_p=1,
        )
    except Exception as exc:  # noqa: BLE001 - surface SDK/network errors clearly
        where = f" at {base_url}" if base_url else ""
        raise LLMError(f"{label} request failed{where}: {exc}") from exc

    content = response.choices[0].message.content
    if not content or not content.strip():
        raise LLMError(f"{label} returned an empty response.")
    return content


def openai_llm_call(prompt: str) -> str:
    api_key = os.getenv("API_KEY")
    if not api_key:
        raise LLMError(
            "OpenAI API key not found. Set API_KEY in your environment or in a "
            ".env file, or point VLLM_BASE_URL at a vLLM server instead "
            "(see .env.example)."
        )
    return _openai_compatible_call(
        prompt, base_url=None, api_key=api_key, model="gpt-4o", label="OpenAI"
    )


def vllm_llm_call(prompt: str) -> str:
    base_url = vllm_base_url()
    if not base_url:  # defensive: callers check first
        raise LLMError("VLLM_BASE_URL is not set.")

    model = (os.getenv("VLLM_MODEL") or "").strip()
    if not model:
        raise LLMError(
            "VLLM_BASE_URL is set but VLLM_MODEL is empty. Set VLLM_MODEL to "
            "the model name your vLLM server serves "
            "(e.g. meta-llama/Llama-3.1-8B-Instruct)."
        )

    # vLLM ignores the key unless started with --api-key; the OpenAI SDK still
    # requires a non-empty string, so default to vLLM's "EMPTY" convention.
    api_key = (os.getenv("VLLM_API_KEY") or "").strip() or "EMPTY"
    return _openai_compatible_call(
        prompt, base_url=base_url, api_key=api_key, model=model, label="vLLM"
    )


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
            f"Local model '{model}' failed (is the Ollama server running and "
            f"the model pulled?): {exc}"
        ) from exc

    content = response.message.content
    if not content or not content.strip():
        raise LLMError(f"Local model '{model}' returned an empty response.")
    return content


def llm_call(prompt: str, model: str = "openai") -> str:
    """Dispatch a prompt to the right backend.

    * ``model == 'openai'`` (the default): use vLLM if ``VLLM_BASE_URL`` is
      configured, otherwise the OpenAI API.
    * any other ``model``: treat it as a local Ollama model name.
    """
    if model == "openai":
        if vllm_base_url():
            return vllm_llm_call(prompt)
        return openai_llm_call(prompt)
    return local_llm_call(prompt, model)
