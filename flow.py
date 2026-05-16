"""The build flow: RTL compile check, file staging, and the OpenROAD run.

This is where the original script had its worst reliability bug: the retry
``while debug_count < 3:`` loop unconditionally ``return``ed on the *first*
failure, so it never actually retried and never used the regenerated config.
That is fixed here -- the loop genuinely retries, and on each failure it feeds
the captured OpenROAD output back into the generators via :func:`debugger`.

Every subprocess result (command, return code, stdout, stderr) is logged so a
failure is always explained, not just reported as "OpenROAD run failed".
"""

import glob
import os
import shutil
import subprocess

from generators import config_mk_generator, constraints_generator
from logging_setup import get_logger
from settings import Settings

MAX_DEBUG_ITERATIONS = 3


class CompilationError(RuntimeError):
    """RTL did not compile with iverilog -- the controller cannot fix RTL."""


def find_flow_directories(settings: Settings):
    """List the design directories under the platform flow path (best-effort)."""
    log = get_logger()
    path = settings.flow_designs_platform
    try:
        return sorted(
            item for item in os.listdir(path)
            if os.path.isdir(os.path.join(path, item))
        )
    except FileNotFoundError:
        log.warning("Flow design path not found: %s", path)
        return None
    except PermissionError:
        log.warning("Permission denied reading flow design path: %s", path)
        return None


def _run(cmd, cwd=None, shell=False):
    """Run a command, logging it and its full output. Returns CompletedProcess."""
    log = get_logger()
    printable = cmd if isinstance(cmd, str) else " ".join(cmd)
    log.info("$ %s", printable)
    result = subprocess.run(
        cmd, cwd=cwd, shell=shell, capture_output=True, text=True
    )
    if result.stdout and result.stdout.strip():
        log.debug("stdout:\n%s", result.stdout.strip())
    if result.returncode == 0:
        log.info("-> exit 0")
    else:
        log.error("-> exit %d", result.returncode)
        if result.stdout and result.stdout.strip():
            tail = "\n".join(result.stdout.strip().splitlines()[-30:])
            log.error("last stdout:\n%s", tail)
        if result.stderr and result.stderr.strip():
            log.error("stderr:\n%s", result.stderr.strip())
    return result


def compile_check(settings: Settings) -> list[str]:
    """Compile the task's .v files with iverilog.

    Returns the list of .v filenames on success. Raises
    :class:`CompilationError` (with the iverilog diagnostics) on failure --
    this controller does not modify RTL, so retrying would be pointless.
    """
    log = get_logger()
    src = settings.task_src_dir
    files = sorted(f for f in os.listdir(src) if f.endswith(".v"))
    log.info("Found %d Verilog file(s) in %s", len(files), src)

    out = os.path.join(src, "_iverilog_check.out")
    cmd = ["iverilog", "-o", out] + [os.path.join(src, f) for f in files]
    result = _run(cmd)
    if os.path.exists(out):
        os.remove(out)

    if result.returncode != 0:
        raise CompilationError(
            "RTL failed to compile with iverilog. Fix the source before "
            "running synthesis. iverilog said:\n" + (result.stderr or "").strip()
        )

    log.info("RTL compiled cleanly.")
    return files


def stage_sources(settings: Settings, files: list[str]) -> str:
    """Copy the task's .v files into OpenROAD's designs/src/<task> directory.

    Returns a concatenated ``name + contents`` string used to prime the
    config.mk prompt.
    """
    log = get_logger()
    dest_dir = os.path.join(settings.flow_designs_src, settings.task)
    os.makedirs(dest_dir, exist_ok=True)

    blob = ""
    for name in files:
        src_path = os.path.join(settings.task_src_dir, name)
        try:
            with open(src_path, "r", encoding="utf-8", errors="replace") as fh:
                blob += f"{name}:\n{fh.read()}\n"
            shutil.copy2(src_path, os.path.join(dest_dir, name))
            log.info("Staged %s", name)
        except OSError as exc:
            log.error("Failed to stage %s: %s", name, exc)
    return blob


def debugger(settings: Settings, error_output: str) -> None:
    """Regenerate config.mk and constraint.sdc, feeding back the OpenROAD error.

    The original script called an *undefined* ``debugger()`` here, which would
    have crashed with ``NameError`` on the first OpenROAD failure. This is the
    intended behaviour: use the failure text to ask the model for a better
    config.
    """
    log = get_logger()
    log.info("Debugger: regenerating config.mk / constraint.sdc from failure...")
    config_mk_generator(settings, error_output=error_output)
    constraints_generator(settings, error_output=error_output)


def _openroad_command(settings: Settings) -> str:
    config_rel = os.path.relpath(settings.design_config_mk, settings.orfs_flow)
    return (
        f"source {settings.orfs_env} && "
        f"make DESIGN_CONFIG=./{config_rel}"
    )


def run_openroad(settings: Settings) -> bool:
    """Run OpenROAD, retrying up to MAX_DEBUG_ITERATIONS with regenerated config.

    Returns True on a successful flow, False once retries are exhausted.
    """
    log = get_logger()
    command = _openroad_command(settings)

    for attempt in range(1, MAX_DEBUG_ITERATIONS + 1):
        log.info("OpenROAD attempt %d/%d", attempt, MAX_DEBUG_ITERATIONS)
        result = _run(["bash", "-c", command], cwd=settings.orfs_flow)

        if result.returncode == 0:
            log.info("OpenROAD run succeeded.")
            return True

        log.error("OpenROAD attempt %d failed.", attempt)
        if attempt == MAX_DEBUG_ITERATIONS:
            log.error(
                "Exhausted %d OpenROAD attempts. Inspect the OpenROAD logs "
                "under %s/logs and the controller log for details.",
                MAX_DEBUG_ITERATIONS, settings.orfs_flow,
            )
            return False

        # Feed the failure back into generation and try again.
        feedback = ((result.stdout or "") + "\n" + (result.stderr or "")).strip()
        try:
            debugger(settings, feedback[-6000:])
        except Exception as exc:  # noqa: BLE001 - keep the loop alive, report it
            log.error("Regeneration during debug failed: %s", exc)
            return False

    return False
