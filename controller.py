"""Entry point: orchestrate an LLM-driven OpenROAD flow run.

Pipeline (same shape as the original ``main()``):

    1. validate the environment (fail fast, all problems at once)
    2. iverilog compile-check the task RTL
    3. stage the RTL into OpenROAD's designs/src tree
    4. generate config.mk + constraint.sdc with the LLM
    5. run OpenROAD, regenerating config from the error and retrying

The original had two structural bugs that are fixed here:

* the inner retry loop returned on the first failure (never retried);
* the outer ``while not main()`` loop had no bound, so an unrecoverable
  failure (e.g. RTL that never compiles) span forever.

Run from the repo root::

    python controller.py            # uses env / .env / defaults
    TASK=mydesign python controller.py
"""

import sys

from flow import (
    CompilationError,
    compile_check,
    find_flow_directories,
    run_openroad,
    stage_sources,
)
from generators import GenerationError, config_mk_generator, constraints_generator
from logging_setup import setup_logging
from settings import ConfigurationError, Settings

MAX_CLEAN_RESTARTS = 3


def run_once(settings: Settings) -> bool:
    """One full attempt. Returns True on a successful OpenROAD run."""
    log = setup_logging(settings.log_dir)
    log.info("Configuration:\n  %s", settings.summary())

    dirs = find_flow_directories(settings)
    if dirs is not None:
        log.info("Platform has %d existing design dir(s).", len(dirs))

    files = compile_check(settings)              # raises CompilationError
    source_blob = stage_sources(settings, files)

    config_mk_generator(settings, files=source_blob)   # raises GenerationError
    constraints_generator(settings)

    return run_openroad(settings)


def main() -> int:
    try:
        settings = Settings.from_env()
        settings.validate()
    except ConfigurationError as exc:
        # No logging yet -- print straight to stderr so the user sees it.
        print(f"[FATAL] {exc}", file=sys.stderr)
        return 2

    log = setup_logging(settings.log_dir)

    for attempt in range(1, MAX_CLEAN_RESTARTS + 1):
        log.info("=== Clean run %d/%d ===", attempt, MAX_CLEAN_RESTARTS)
        try:
            if run_once(settings):
                log.info("SUCCESS: OpenROAD flow completed for '%s'.",
                         settings.task)
                return 0
            log.warning("Run %d did not succeed.", attempt)
        except CompilationError as exc:
            # The controller cannot fix RTL -- retrying is pointless.
            log.error("Unrecoverable: %s", exc)
            log.error("Aborting (RTL must be fixed before synthesis).")
            return 1
        except GenerationError as exc:
            log.error("Generation problem: %s", exc)
            if attempt == MAX_CLEAN_RESTARTS:
                log.error("Giving up after %d clean runs.", MAX_CLEAN_RESTARTS)
                return 1
            log.info("Retrying from a clean generation...")
        except KeyboardInterrupt:
            log.warning("Interrupted by user.")
            return 130
        except Exception:  # noqa: BLE001 - last-resort visibility
            log.exception("Unexpected error during run %d.", attempt)
            if attempt == MAX_CLEAN_RESTARTS:
                return 1

    log.error("FAILED: no successful OpenROAD run after %d attempts. "
              "See the log file for the full diagnostics.",
              MAX_CLEAN_RESTARTS)
    return 1


if __name__ == "__main__":
    sys.exit(main())
