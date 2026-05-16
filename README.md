# Openroad-Controller

An LLM-driven controller for the
[OpenROAD-flow-scripts](https://github.com/The-OpenROAD-Project/OpenROAD-flow-scripts)
RTL-to-GDS flow.

Given a Verilog design, it:

1. compile-checks the RTL with `iverilog`,
2. stages the sources into the OpenROAD `designs/src` tree,
3. uses an LLM to generate a `config.mk` and a `constraint.sdc`,
4. runs the OpenROAD `make` flow, and
5. on failure, feeds the OpenROAD error back to the LLM, regenerates the
   config/constraints, and retries.

---

## Quick start

```bash
git clone git@github.com:UMN-APEX-Lab/Openroad-Controller.git
cd Openroad-Controller

python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env          # then put your OpenAI key in API_KEY

# Put your design's Verilog here:
mkdir -p src/kiwih_tt_top
cp /path/to/your/*.v src/kiwih_tt_top/

# Point at your OpenROAD-flow-scripts checkout (or use ORFS_ROOT, see below):
export ORFS_ROOT=/abs/path/to/OpenROAD-flow-scripts

python controller.py
```

A successful run ends with `SUCCESS: OpenROAD flow completed`. Everything that
happened (commands, exit codes, stdout/stderr, regeneration attempts) is also
written to `logs/openroad_main_log.txt`.

---

## Prerequisites

| Requirement | Notes |
|---|---|
| Python 3.10+ | uses `X \| Y` typing and dataclasses |
| `iverilog` | Icarus Verilog, on `PATH` (`sudo apt-get install iverilog`) |
| OpenROAD-flow-scripts | a working checkout with `env.sh` |
| OpenAI API key **or** a vLLM server | one LLM backend is required (see below) |
| `ollama` server | only when using a local Ollama model |

The controller checks **all** of these before doing any work and prints a
single report listing everything that is missing, so you can fix it in one
pass instead of discovering problems one at a time.

---

## LLM backend (OpenAI **or** vLLM)

vLLM serves an OpenAI-compatible API, so the controller uses the same client
for both. The switch is a single line in `.env`:

- **`VLLM_BASE_URL` empty / unset → OpenAI** (uses `API_KEY`).
- **`VLLM_BASE_URL` set → vLLM** (OpenAI's `API_KEY` is *not* required).

```bash
# Use OpenAI (default): leave VLLM_BASE_URL empty
API_KEY=sk-...

# Use vLLM instead: just point it at your server
VLLM_BASE_URL=http://localhost:8000/v1
VLLM_MODEL=meta-llama/Llama-3.1-8B-Instruct
# VLLM_API_KEY=...   # only if the server was started with --api-key
```

Validation enforces this: with no vLLM endpoint and no `API_KEY` you get a
clear "neither backend usable" message; with `VLLM_BASE_URL` set but
`VLLM_MODEL` empty it tells you to set the served model name. The startup
summary prints which backend a run will actually use.

(An explicit `LLM_MODEL` other than `openai` still routes to a local Ollama
model, unchanged.)

---

## Configuration

All settings are environment variables (read from the shell or a `.env`
file). The only hard requirement is one usable LLM backend.

| Variable | Default | Meaning |
|---|---|---|
| `TASK` | `kiwih_tt_top` | design name; also the `src/<TASK>` folder name |
| `TECHNOLOGY` | `sky130hd` | OpenROAD platform |
| `LLM_MODEL` | `openai` | `openai` (→ vLLM/OpenAI), or an Ollama model name |
| `VLLM_BASE_URL` | – | vLLM OpenAI-compatible URL; **empty ⇒ use OpenAI** |
| `VLLM_MODEL` | – | model served by vLLM (required when `VLLM_BASE_URL` set) |
| `VLLM_API_KEY` | `EMPTY` | token, only if vLLM started with `--api-key` |
| `API_KEY` | – | OpenAI API key (used only when no `VLLM_BASE_URL`) |
| `ORFS_ROOT` | `../OpenROAD-flow-scripts` | path to OpenROAD-flow-scripts |
| `SRC_DIR` | `src` | directory containing `<TASK>/*.v` |
| `LOG_DIR` | `logs` | where the controller log is written |
| `CONFIG_DIR` | `config` | LLM prompt templates (shipped with the repo) |

Relative paths are resolved against the repo directory, **not** the current
working directory, so the controller works no matter where you launch it from.

---

## Project layout

The original single script has been split into focused modules. The behaviour
is the same; it is just organised and hardened.

| File | Responsibility |
|---|---|
| `controller.py` | **Entry point.** Orchestrates the pipeline and the bounded clean-restart loop. |
| `settings.py` | `Settings` dataclass: path resolution + one-shot prerequisite `validate()`. |
| `logging_setup.py` | Console + file logging with severity levels (replaces the old `logger()`). |
| `generators.py` | LLM generation of `config.mk` / `constraint.sdc` and robust markdown extraction. |
| `flow.py` | `iverilog` compile-check, source staging, the OpenROAD run + retry/`debugger`. |
| `gen.py` | LLM backend (`llm_call`) — vLLM, OpenAI, or local Ollama. |
| `config/` | Prompt templates: `configurations.txt`, `rules.txt`, `example.txt`, `constraint_example.txt`. |
| `src/<TASK>/` | **You provide this** — the Verilog for the design (git-ignored). |
| `logs/` | Run logs (git-ignored). |

Import flow: `controller.py` → `flow.py` → `generators.py` → `gen.py`, with
`settings.py` and `logging_setup.py` used throughout. Run from the repo root so
these sibling imports resolve.

---

## What changed vs. the original script

Functional behaviour is preserved; the changes target **reliability** and
**error visibility**:

- **Fixed the broken retry loop.** The original
  `while debug_count < 3:` loop `return`ed on the *first* failure, so it never
  retried and never used the regenerated config. It now genuinely retries up
  to 3 times, each time feeding the OpenROAD error back into generation.
- **Defined `debugger()`.** It was *called but never defined* in the original,
  so the first OpenROAD failure crashed with `NameError`. It now regenerates
  `config.mk`/`constraint.sdc` from the failure output.
- **Bounded the outer loop.** `while not main()` could spin forever on an
  unrecoverable error (e.g. RTL that never compiles). It now stops after a set
  number of clean restarts and distinguishes *unrecoverable* (bad RTL) from
  *retryable* (config) failures.
- **Up-front validation.** Missing `iverilog`, OpenROAD, sources, templates or
  API key are reported together, before any work starts, with fix hints.
- **Real logging.** Severity levels (`INFO`/`WARNING`/`ERROR`), every command
  with its exit code and captured stdout/stderr, full tracebacks in the log
  file. The old logger silently failed if `logs/` did not exist.
- **Crash-proof markdown extraction.** `config_mk_extractor` no longer throws
  `IndexError` when the model omits the ```` ```makefile ```` fence; it
  degrades and warns. Empty model output is reported instead of silently
  writing an empty config that fails deep inside OpenROAD.
- **No CWD-relative paths / no Python 3.12-only f-strings.** Paths anchor at
  the repo and are env-overridable; the nested same-quote f-string that
  required Python 3.12 was removed.
- **Cleaned imports** (dropped unused `re`, `time`, `uvicorn`, etc.) and
  wrapped every LLM/network/file call so failures say *what* went wrong.
- **vLLM support.** Any OpenAI-compatible vLLM server can be used by setting
  `VLLM_BASE_URL`; leaving it empty transparently falls back to OpenAI. No new
  dependency (the OpenAI SDK is reused with a custom `base_url`).

---

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `[FATAL] Cannot start: ...` | Read the bullet list — each line is an actionable fix. |
| `OpenAI API key not found` | Set `API_KEY`, or set `VLLM_BASE_URL` to use vLLM instead. |
| `neither LLM backend is usable` | No `VLLM_BASE_URL` and no `API_KEY` — provide one. |
| `VLLM_BASE_URL is set but VLLM_MODEL is empty` | Set `VLLM_MODEL` to the model name your vLLM server serves. |
| `vLLM request failed at <url>` | Server unreachable / wrong URL / model not served — check the vLLM server. |
| `RTL failed to compile with iverilog` | Fix your Verilog in `src/<TASK>/`; the controller does not edit RTL. |
| `ORFS_ROOT does not exist` | Set `ORFS_ROOT` to your OpenROAD-flow-scripts path. |
| OpenROAD fails 3× | See `logs/openroad_main_log.txt` and OpenROAD's own logs under `$ORFS_ROOT/flow/logs`. |
| Local model errors | Ensure the Ollama server is running and the model is pulled. |
