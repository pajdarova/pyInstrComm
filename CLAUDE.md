# Basic commands

## Preferences

- CLAUDE.md, MEMORY.md, subdirectory memory/ are kept directly in the project folder root for portability between machines and are integral part of the repository

- Files in the repository are in US English even that the conversation is in a different language


## Instructions

- At the start of a session, read this file and MEMORY.md (if it exists). The MEMORY.md should contain an index and short description of files in memory/ directory.

- At the end of the work, record very important new facts/decisions here and other in memory/. Update the index MEMORY.md.

- After brainstorming (Claude as sparring partner/advisor/opponent), summarize the key conclusions and decisions into a separate file in memory/ (e.g. memory/brainstorm_<topic>.md) — not the full transcript of the discussion, just the substance. Update the index MEMORY.md.

- Write detailed documentation of code into the source files. If the documentation is missing, add it in the well readable form.

- Commit only when the user asks. After every commit, always push to GitHub right away, so that the copies on the individual machines do not diverge (Experiment-Skeleton-System depends on this package).


# CLAUDE.md - project state

## What this is

`pyinstrcomm`: command/response communication with laboratory instruments over serial ports (pyserial) and GPIB, USB, LAN (PyVISA); class `InstrComm`. Split off from the Experiment-Skeleton-System project on 2026-12-16, in the same way as pyPicoCommands. GitHub: https://github.com/pajdarova/pyInstrComm (branch `main`). Experiment-Skeleton-System uses this package and has no copy of its own.

- Layout: `src/pyinstrcomm/` (`instrcomm.py` main module, `__main__.py` console), `tests/test_instrcomm.py`, `docs/HW_TEST_PLAN.md`.
- License: MIT, taken over from pyPicoCommands.
- pyserial is the only required dependency; PyVISA is the optional extra `visa`. Both are imported only when an address needs them.

## Python environment

- This project has no virtual environment of its own. It is installed as an editable package (`uv pip install -e`) in the `.venv` of the Experiment-Skeleton-System project (Python 3.15, `uv`), so changes here take effect there at once. Run the tests with that Python:
  `<path to Experiment-Skeleton-System>/.venv/Scripts/python.exe -B -m unittest discover tests`
- Dependencies are deliberately not pinned: the project runs on the freshest versions. If something breaks after an upgrade, fix the code or report it rather than pinning versions.
- Build check: `uv build`; test an install in a throw-away venv.

## Hardware status

- Nothing has been verified on a real serial port or GPIB instrument yet; the checklist is `docs/HW_TEST_PLAN.md`.
- Verified without instruments: simulator, pyserial `loop://` and `socket://`, pyvisa-sim, NI-VISA 20.0 with a local TCP server.
