# pyinstrcomm: origin and decisions (2026-12-16)

- Merged from `GenSerial` (pyserial) and `PVSerial` (PyVISA) of Experiment-Skeleton-System, then split off into this repository at Andrea's wish. Package `pyinstrcomm`, class `InstrComm`, exceptions `ExceptionInstrComm...`.
- The transport is chosen by the ADDRESS, never by the presence of NI drivers (Andrea). `COM3`, `/dev/...`, `xxx://` URLs -> pyserial; names with `::` and NI MAX aliases -> PyVISA; `SIM` -> simulator. `ASRL3::INSTR` forces a serial port through VISA.
- One setting `address` replaces `port` / `resource` of the older modules.
- VISA library search (`backend=""`): `PYVISA_LIBRARY`, PyVISA's own search (`@ivi`), then `System32\nivisa64.dll` (NI-VISA can work while the shared `visa32.dll` is missing). A library counts only if a session opens. pyvisa-py is never taken automatically.
- Bugs of the older modules fixed here: `socket://` was read byte by byte (`in_waiting` is only 0/1); `TCPIP...::SOCKET` through real VISA lost replies (`VI_ATTR_SUPPRESS_END_EN` must be off; simulators do not show it).
- Planned: `listen(callback)` for devices that send data on their own (proposal, not implemented). Waiting in the background belongs to the application (Experiment-Skeleton-System), the functions here stay blocking and interruptible by `stop_event`.
- The name on PyPI has not been checked. GitHub: https://github.com/pajdarova/pyInstrComm (public, branch `main`).
