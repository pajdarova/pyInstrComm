# pyinstrcomm

One set of commands for talking to laboratory instruments, whatever cable they
use. Serial ports go through `pyserial`, GPIB, USB and LAN instruments through
`PyVISA`; the address decides which one is used.

```python
from pyinstrcomm import InstrComm

# serial device: no VISA needed
with InstrComm("COM3", baudrate=115200, tx_term="CR", rx_term="LF",
               error_pattern=r"^E") as laser:
    laser.write("FE1")
    print(laser.query("GL?"))

# GPIB instrument: PyVISA with NI-VISA
with InstrComm("GPIB0::22::INSTR", tx_term="LF", timeout=2.0) as dmm:
    print(dmm.idn())
    print(dmm.query_values("FETC?"))
```

| Address | Library |
|---------|---------|
| `COM3`, `/dev/ttyUSB0`, `loop://`, `socket://host:port` | pyserial |
| `GPIB0::22::INSTR`, `USB0::...`, `TCPIP0::...`, NI MAX alias | PyVISA |
| `SIM` | built-in simulator, no library or hardware |

Features: text and binary transactions, echo check, ACK/NAK, binary frames with
checksums, IEEE 488.2 blocks, status byte / SRQ / trigger on GPIB, timeouts per
stage, and `stop()` from any thread, which ends the running call with all its
steps.

## Install

```bash
pip install .            # serial ports only
pip install ".[visa]"    # with PyVISA; GPIB needs NI-VISA and NI-488.2 too
```

Not published on PyPI yet.

## Documentation

`python -c "import pyinstrcomm.instrcomm as m; help(m)"` prints the complete
description: the transaction step by step, terminators, timeouts, waiting modes
and all settings.

## Tests and tools

```bash
pip install ".[test]"
python -m unittest discover tests       # 92 tests, no hardware needed
python -m pyinstrcomm list              # serial ports, VISA devices, VISA library
python -m pyinstrcomm COM3 115200       # interactive console with traffic log
```

## Status

| Connection | Status |
|------------|--------|
| simulator, `loop://`, `socket://`, NI-VISA over local TCP | tested |
| real serial ports | not yet tested on hardware |
| GPIB, USBTMC, VXI-11 | not yet tested on hardware |

The checklist is `docs/HW_TEST_PLAN.md`.

## License

MIT, see `LICENSE`.
