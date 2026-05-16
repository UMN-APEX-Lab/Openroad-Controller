"""Run configuration and prerequisite validation.

The original script hard-coded every path as a ``../..`` fragment relative to
the current working directory, so it broke the moment it was run from anywhere
else. Here all paths are:

* resolved to absolute paths anchored at the repo (not the CWD), and
* overridable via environment variables, and
* validated up front with a single, actionable report instead of a random
  ``FileNotFoundError`` deep in the run.

Environment variables (all optional, defaults shown):

    TASK            design name              (default: kiwih_tt_top)
    TECHNOLOGY      OpenROAD platform        (default: sky130hd)
    LLM_MODEL       gen.llm_call model       (default: openai)
    ORFS_ROOT       OpenROAD-flow-scripts    (default: ../OpenROAD-flow-scripts)
    SRC_DIR         dir holding <TASK>/*.v   (default: <repo>/src)
    LOG_DIR         log output directory     (default: <repo>/logs)
    CONFIG_DIR      LLM prompt templates     (default: <repo>/config)
"""

import os
import shutil
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

REPO_ROOT = os.path.dirname(os.path.abspath(__file__))

_TEMPLATE_FILES = (
    "configurations.txt",
    "rules.txt",
    "example.txt",
    "constraint_example.txt",
)


class ConfigurationError(RuntimeError):
    """Raised when the environment is not ready for a run.

    Carries a list of every problem found so the user can fix them all at
    once rather than rerunning to discover the next one.
    """


def _abs(path: str) -> str:
    """Resolve ``path`` to absolute, anchoring relatives at the repo root."""
    return path if os.path.isabs(path) else os.path.normpath(
        os.path.join(REPO_ROOT, path)
    )


@dataclass
class Settings:
    task: str
    technology: str
    llm_model: str
    orfs_root: str
    src_dir: str
    log_dir: str
    config_dir: str
    vllm_base_url: str  # empty string => use OpenAI
    vllm_model: str     # required only when vllm_base_url is set

    # --- Derived OpenROAD-flow-scripts paths -----------------------------
    @property
    def orfs_flow(self) -> str:
        return os.path.join(self.orfs_root, "flow")

    @property
    def orfs_env(self) -> str:
        return os.path.join(self.orfs_root, "env.sh")

    @property
    def flow_designs_platform(self) -> str:
        return os.path.join(self.orfs_flow, "designs", self.technology)

    @property
    def flow_designs_src(self) -> str:
        return os.path.join(self.orfs_flow, "designs", "src")

    @property
    def flow_config_path(self) -> str:
        return os.path.join(self.flow_designs_platform, self.task)

    @property
    def design_config_mk(self) -> str:
        return os.path.join(self.flow_config_path, "config.mk")

    @property
    def design_sdc(self) -> str:
        return os.path.join(self.flow_config_path, "constraint.sdc")

    @property
    def task_src_dir(self) -> str:
        return os.path.join(self.src_dir, self.task)

    def template(self, name: str) -> str:
        return os.path.join(self.config_dir, name)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            task=os.getenv("TASK", "kiwih_tt_top"),
            technology=os.getenv("TECHNOLOGY", "sky130hd"),
            llm_model=os.getenv("LLM_MODEL", "openai"),
            orfs_root=_abs(os.getenv("ORFS_ROOT", "../OpenROAD-flow-scripts")),
            src_dir=_abs(os.getenv("SRC_DIR", "src")),
            log_dir=_abs(os.getenv("LOG_DIR", "logs")),
            config_dir=_abs(os.getenv("CONFIG_DIR", "config")),
            vllm_base_url=(os.getenv("VLLM_BASE_URL") or "").strip(),
            vllm_model=(os.getenv("VLLM_MODEL") or "").strip(),
        )

    @property
    def backend(self) -> str:
        """Which LLM backend a default ('openai') run will actually use."""
        if self.llm_model != "openai":
            return f"ollama:{self.llm_model}"
        return "vllm" if self.vllm_base_url else "openai"

    def validate(self) -> None:
        """Check every prerequisite and raise once with all problems found."""
        problems: list[str] = []

        if shutil.which("iverilog") is None:
            problems.append(
                "`iverilog` was not found on PATH. Install Icarus Verilog "
                "(e.g. `sudo apt-get install iverilog`)."
            )

        if not os.path.isdir(self.orfs_root):
            problems.append(
                f"ORFS_ROOT does not exist: {self.orfs_root}\n"
                "    Clone OpenROAD-flow-scripts or set ORFS_ROOT to its path."
            )
        elif not os.path.isfile(self.orfs_env):
            problems.append(
                f"OpenROAD env.sh not found: {self.orfs_env}\n"
                "    ORFS_ROOT points somewhere, but it is not a valid "
                "OpenROAD-flow-scripts checkout."
            )

        if not os.path.isdir(self.task_src_dir):
            problems.append(
                f"Source directory for task '{self.task}' not found: "
                f"{self.task_src_dir}\n"
                "    Put your <task>/*.v files there or set SRC_DIR / TASK."
            )
        elif not any(f.endswith(".v") for f in os.listdir(self.task_src_dir)):
            problems.append(
                f"No .v files found in {self.task_src_dir}."
            )

        if not os.path.isdir(self.config_dir):
            problems.append(f"Template directory not found: {self.config_dir}")
        else:
            for name in _TEMPLATE_FILES:
                if not os.path.isfile(self.template(name)):
                    problems.append(
                        f"Missing prompt template: {self.template(name)}"
                    )

        if self.llm_model == "openai":
            if self.vllm_base_url:
                # vLLM path: an endpoint is configured, so OpenAI's API_KEY is
                # not needed -- but vLLM needs an explicit served model name.
                if not self.vllm_model:
                    problems.append(
                        "VLLM_BASE_URL is set but VLLM_MODEL is empty. Set "
                        "VLLM_MODEL to the model your vLLM server serves "
                        "(e.g. meta-llama/Llama-3.1-8B-Instruct)."
                    )
            elif not os.getenv("API_KEY"):
                problems.append(
                    "No vLLM endpoint configured (VLLM_BASE_URL is empty) and "
                    "API_KEY is not set, so neither LLM backend is usable. "
                    "Either set API_KEY for OpenAI or set VLLM_BASE_URL "
                    "(+ VLLM_MODEL) to point at a vLLM server."
                )

        if problems:
            raise ConfigurationError(
                "Cannot start: the run environment is not ready.\n  - "
                + "\n  - ".join(problems)
            )

    def summary(self) -> str:
        backend = self.backend
        if backend == "vllm":
            backend += f" ({self.vllm_base_url}, model={self.vllm_model})"
        return (
            f"task={self.task}  technology={self.technology}  "
            f"llm_backend={backend}\n"
            f"  ORFS_ROOT  : {self.orfs_root}\n"
            f"  SRC_DIR    : {self.task_src_dir}\n"
            f"  CONFIG_DIR : {self.config_dir}\n"
            f"  LOG_DIR    : {self.log_dir}"
        )
