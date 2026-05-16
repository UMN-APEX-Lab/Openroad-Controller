"""LLM-driven generation of ``config.mk`` and ``constraint.sdc``.

Behaviour matches the original ``config_mk_generator`` / ``constraints_generator``
/ ``config_mk_extractor`` functions, hardened so that:

* a missing prompt-template file reports *which* file and stops cleanly,
* the markdown extractor no longer crashes with ``IndexError`` when the model
  forgets the ```` ```makefile ```` fence (it degrades gracefully and warns),
* an empty / unusable model response raises a clear error instead of silently
  writing an empty config that fails much later inside OpenROAD.
"""

import os

import gen
from logging_setup import get_logger
from settings import Settings


class GenerationError(RuntimeError):
    """Raised when a usable config.mk / constraint.sdc could not be produced."""


def _read_template(path: str) -> str:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()
    except OSError as exc:
        raise GenerationError(
            f"Could not read prompt template '{path}': {exc}"
        ) from exc


def config_mk_extractor(text: str) -> str:
    """Pull the config.mk body out of a markdown response.

    Tries ```` ```makefile ````, then any ```` ``` ```` fence, then falls back
    to the raw text. Raises :class:`GenerationError` only if nothing usable is
    left, so a slightly malformed response does not abort the whole run.
    """
    log = get_logger()

    if "```makefile" in text:
        body = text.split("```makefile", 1)[1].split("```", 1)[0]
    elif "```" in text:
        log.warning(
            "Model response had no ```makefile fence; using the first generic "
            "code block instead."
        )
        body = text.split("```", 2)[1]
        # Drop a leading language tag line such as 'makefile' or 'make'.
        first, _, rest = body.partition("\n")
        if first.strip().lower() in {"makefile", "make", "mk"}:
            body = rest
    else:
        log.warning(
            "Model response contained no code fence; using the raw text as "
            "config.mk."
        )
        body = text

    body = body.strip("\n")
    if not body.strip():
        raise GenerationError(
            "The model did not return any usable config.mk content."
        )
    return body + "\n"


def _strip_code_fence(text: str) -> str:
    """Best-effort unwrap of a single fenced block for SDC output."""
    if "```" not in text:
        return text.strip() + "\n"
    body = text.split("```", 2)[1]
    first, _, rest = body.partition("\n")
    if first.strip().lower() in {"sdc", "tcl"}:
        body = rest
    return body.strip("\n") + "\n"


def config_mk_generator(settings: Settings, files: str = "",
                         error_output: str | None = None) -> None:
    """Generate ``config.mk`` for the task, optionally fed a prior error."""
    log = get_logger()

    configurations = _read_template(settings.template("configurations.txt"))
    rules = _read_template(settings.template("rules.txt"))
    example = _read_template(settings.template("example.txt"))

    pre_knowledge = (
        f"The design name is {settings.task} and the technology is "
        f"{settings.technology}, don't leave anything for me to fill out."
    )
    if error_output:
        pre_knowledge += (
            "\nThe previous config.mk caused the following error when run in "
            "the terminal:\n" + error_output
        )

    prompt = (
        f"{pre_knowledge}\n{configurations}\n{rules}\n{example}"
        f"You are going to generate the config.mk file for OpenROAD. Keep it "
        f"safe and simple, do not over-complicate it. For design "
        f"{settings.task} in {settings.technology} technology, use markdown "
        f"syntax and wrap the complete config.mk file in ```makefile and ```. "
        f"Do nothing else; keep it to the minimum safe configuration. The "
        f"following is the list of files that need to be synthesized: {files}"
    )

    log.info("Generating config.mk (%s)...", settings.task)
    try:
        response = gen.llm_call(prompt, model=settings.llm_model)
    except Exception as exc:  # noqa: BLE001 - wrap LLM/network failures
        raise GenerationError(f"config.mk generation failed: {exc}") from exc

    body = config_mk_extractor(response)
    os.makedirs(settings.flow_config_path, exist_ok=True)
    with open(settings.design_config_mk, "w", encoding="utf-8") as fh:
        fh.write(body)
    log.info("Wrote %s (%d bytes)", settings.design_config_mk, len(body))


def constraints_generator(settings: Settings,
                          error_output: str | None = None) -> None:
    """Generate ``constraint.sdc`` for the task, optionally fed a prior error."""
    log = get_logger()

    constraints = _read_template(settings.template("configurations.txt"))
    rules = _read_template(settings.template("rules.txt"))
    example = _read_template(settings.template("constraint_example.txt"))

    pre_knowledge = ""
    if error_output:
        pre_knowledge = (
            "The previous constraint.sdc caused the following error when run "
            "in the terminal:\n" + error_output + "\n"
        )

    prompt = (
        f"{pre_knowledge}{constraints}\n{rules}\n{example}"
        f"You are going to generate the constraint.sdc file for OpenROAD. For "
        f"design {settings.task} in {settings.technology} technology, generate "
        f"the SDC constraints for the design."
    )

    log.info("Generating constraint.sdc (%s)...", settings.task)
    try:
        response = gen.llm_call(prompt, model=settings.llm_model)
    except Exception as exc:  # noqa: BLE001 - wrap LLM/network failures
        raise GenerationError(f"constraint.sdc generation failed: {exc}") from exc

    body = _strip_code_fence(response)
    if not body.strip():
        raise GenerationError(
            "The model did not return any usable constraint.sdc content."
        )
    os.makedirs(settings.flow_config_path, exist_ok=True)
    with open(settings.design_sdc, "w", encoding="utf-8") as fh:
        fh.write(body)
    log.info("Wrote %s (%d bytes)", settings.design_sdc, len(body))
