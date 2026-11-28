# OWON OEL1530 SCPI driver

A small Python driver, command-line interface, and self-test for the
**OWON OEL1530** programmable DC electronic load (150 V / 30 A / 300 W).

- SCPI over the USB-serial port (CH340, 115200 8N1)
- CC, CV, CR, CP and dynamic CC
- Input relay, short simulation, protection thresholds, 4-wire sense control
- Measurement readback and a repeatable health check
- No dependencies beyond `pyserial`

The command set is probably shared with other OEL15/30/60 models, but only the
OEL1530 was tested. The firmware quirks in section 4 are specific to the
tested firmware.

## Files

| File | Purpose |
|---|---|
| [`owon_oel1530.py`](owon_oel1530.py) | driver class and command-line interface |
| [`healthcheck.py`](healthcheck.py) | no-source and optional loaded self-test |

## Requirements

- Python 3.10 or newer
- `pyserial` 3.5 or newer
- A CH340 USB-serial driver. Windows usually installs it automatically; Linux
  uses the in-kernel `ch341` driver.

## Install

```bash
pip install -r requirements.txt
```

## Quick start

```python
from owon_oel1530 import OwonOEL1530

with OwonOEL1530("COM7") as load:
    load.remote()
    print(load.idn())              # OWON,OEL1530,26221569,FV:V1.5.0
    load.set_current(0.5)          # selects CC and sets 0.5 A
    load.input_on()
    print(load.measure())          # Measurement(volts=..., amps=..., watts=...)
# Leaving the block turns the input off and returns the unit to local mode.
```

The constructor requires a port. There is no auto-detect; use `find_port()`
or pass a port explicitly:

```python
from owon_oel1530 import OwonOEL1530, find_port

port = find_port()                 # CH340 / USB-serial candidate
with OwonOEL1530(port) as load:
    ...
```

`find_port()` matches USB VID `0x1a86` (CH340) and a few description strings.
Other CH340 devices can match too, so pass the port explicitly when more than
one is attached.

### Command line examples

The CLI auto-detects the adapter. `--port` must come before the subcommand.

```bash
python owon_oel1530.py id
python owon_oel1530.py status
python owon_oel1530.py --port COM7 cc 0.5 --seconds 3
python owon_oel1530.py --port COM7 cr 100 --seconds 2
python owon_oel1530.py --port COM7 cp 1.0 --seconds 2
python owon_oel1530.py --port COM7 dyn 0.1 0.5 --high-ms 1 --low-ms 1 --seconds 3
python owon_oel1530.py --port COM7 sense on
python owon_oel1530.py --port COM7 off
```

Every command turns the input off and returns to local mode on exit, including
after an error or Ctrl+C. The `cv` subcommand prints a warning because a load in
CV mode will try to pull the source down.

## Health check

```bash
python healthcheck.py # no source needed; input ends off
python healthcheck.py --load --max-current 0.8 --soak 300 # source needed, recommend power supply CV at 12V with a 1A limit
```

The no-source run checks identity, 50 SCPI command triplets, setpoint
round-trips across the full range, dynamic configuration, error handling, the
input relay, short simulation, and local/remote transitions.

`--load` adds CC accuracy, CR 100 ohm, CP 1 W, a 50% dynamic average, and an
optional soak. It requires a current-limited source; **12 V / 1 A** is a safe
starting point. The script refuses to run the loaded checks if it measures less
than 1 V at the terminals. It turns the input off on exit and returns an exit
code of 0 only if every check passes.

## 1. Wiring and remote sense

The load has main input terminals and a separate sense pair. Remote sense is **off by default**

| Condition | Behavior |
|---|---|
| Sense off | Load regulates at its own terminals. DUT sees `V_terminal - I*R_cable`. |
| Sense on, leads at DUT | Load regulates at the DUT. Correct 4-wire behavior. |
| **Sense on, leads open** | Load reads a **false low voltage**. Do not use. |

## 2. Driver API

The class is a thin SCPI wrapper; the CLI and health check are built on it.
Loading helpers turn the input off in a `finally` block.

| Method | Purpose |
|---|---|
| `idn()` | `*IDN?` |
| `remote()` / `local()` | `SYST:REM` / `SYST:LOC` |
| `set_program("NORM"/"OCP"/"OPP"/"BATTERY")` | Select the test program |
| `get_program()` | `MODE?` (returns the raw numeric reply) |
| `set_function("CURR"/"VOLT"/"RES"/"POW"/"DYN")` | Select operating mode and verify |
| `get_function()` | `FUNC?`, lower-case name |
| `set_current(a)` / `set_voltage(v)` / `set_resistance(r)` / `set_power(w)` | Set level; switches function by default |
| `get_current()` / `get_voltage()` / `get_resistance()` / `get_power()` | Read back the setpoint |
| `input_on()` / `input_off()` / `input_state()` | Input relay |
| `short(on)` / `get_short()` | Short simulation and readback |
| `measure()` | `Measurement(volts, amps, watts, flags)` |
| `measure_voltage()` / `measure_current()` / `measure_power()` | Individual readings |
| `set_remote_sense(bool)` / `get_remote_sense()` | 4-wire sense control |
| `set_protection("CURR"/"VOLT"/"POW", value)` / `get_protection(kind)` | Protection thresholds |
| `configure_dynamic(low, high, high_dwell_ms, low_dwell_ms, slew_rise, slew_fall, mode)` | Dynamic CC |
| `get_dynamic()` | Read back the dynamic configuration |
| `load_constant("CC"/"CV"/"CR"/"CP", value, seconds)` | Set, enable, sample, always off |
| `load_dynamic(seconds)` | Enable a configured dynamic setup, sample, always off |

The context manager always attempts `INP 0` and `SYST:LOC` before closing the
port. `close()` alone does not change the load state.

## 3. SCPI map

### Identity and system

| Command | Reply / meaning |
|---|---|
| `*IDN?` | `OWON,OEL1530,26221569,FV:V1.5.0` |
| `SYST:REM` | take remote control (panel keys inactive except SHIFT+On/Off) |
| `SYST:LOC` | return to local |
| `MODE NORM` | test program: `NORM`, `OCP`, `OPP`, `BATTERY` |
| `MODE?` | `0` for NORM |
| `SYST:SENS 1/0` | remote sense on/off |
| `SYST:SENS?` | `ON` / `OFF` |

### Operating mode

`MODE` is **not** CC/CV/CR/CP. Use `FUNC`.

| Function | Select | Query reply |
|---|---|---|
| Constant current | `FUNC CURR` | `current` |
| Constant voltage | `FUNC VOLT` | `voltage` |
| Constant resistance | `FUNC RES` | `resistance` |
| Constant power | `FUNC POW` | `power` |
| Dynamic | `FUNC DYN` | `dynamic` |

Levels are mode-dependent. `VOLT`, `RES` and `POW` are ignored while another
function is active; the driver switches function automatically.

| Level | Set | Query |
|---|---|---|
| CC | `CURR 0.500` | `CURR?` -> `0.500` |
| CV | `VOLT 1.000` | `VOLT?` -> `1.000` |
| CR | `RES 100` | `RES?` -> `100.00` |
| CP | `POW 1.0` | `POW?` -> `1.000` |

### Input and measurement

| Command | Reply |
|---|---|
| `INP 1` / `INP 0` | input on/off |
| `INP?` | `ON` / `OFF` |
| `INP:SHOR 1/0` | short simulation on/off |
| `INP:SHOR?` | `ON` / `OFF` |
| `MEAS:VOLT?` | volts |
| `MEAS:CURR?` | amps |
| `MEAS:POW?` | watts |
| `MEAS:ALL:INFO?` | `V,I,P,flag,flag,flag` (e.g. `0.000,0.000,0.000,OFF,OFF,OFF`) |
| `MEAS:ALL?` | **ERR** on this firmware - use `MEAS:ALL:INFO?` |

### Protection defaults on the tested unit

| Query | Default |
|---|---|
| `CURR:PROT?` | 32.000 A |
| `VOLT:PROT?` | 155.000 V |
| `POW:PROT?` | 320.000 W |

### Dynamic mode

| Command | Meaning |
|---|---|
| `DYN:MODE CONT` / `PULS` | continuous / pulse |
| `DYN:HIGH 0.500` | high current |
| `DYN:LOW 0.100` | low current |
| `DYN:HIGH:DWEL 0.1` | high dwell, **milliseconds** |
| `DYN:LOW:DWEL 0.1` | low dwell, **milliseconds** |
| `DYN:SLEW:RISE 2.0` | rise slope, A/us |
| `DYN:SLEW:FALL 2.0` | fall slope, A/us |
| `DYN:SLEW?` | empty on this firmware - use RISE/FALL queries |

## 4. Firmware quirks

1. **Dynamic dwell is milliseconds, not seconds.** The manual says seconds.
   Minimum 0.1 ms -> 0.2 ms period -> **5 kHz**, which matches the advertised maximum.
2. **`MODE` is the test program.** `MODE CC` returns `ERR`. Use `FUNC CURR`.
3. **`MEAS:ALL?` returns `ERR`.** Use `MEAS:ALL:INFO?`.
4. **`DYN:SLEW?` returns empty.** Query `DYN:SLEW:RISE?` / `DYN:SLEW:FALL?`.
5. **`INP?` returns `ON`/`OFF`**, not `1`/`0`, while `SYST:SENS?` also returns
   `ON`/`OFF`.
6. **Dynamic duty is compressed toward 50% at short dwells.** The per-level
   timing overhead is roughly 0.1 ms, so 0.1/0.9 ms reads as 18.5% duty rather
   than 10%. At 1-9 ms the average is within 0.01 A. Use dwells of 1 ms or
   more when the duty ratio matters, or calibrate empirically.

## 5. Dynamic duty at short dwells

The average current is accurate at longer dwells but compressed toward 50% at
short ones. Measured with 0.1 <-> 0.5 A:

| High / low (ms) | Set duty | Expected avg | Measured avg | Error |
|---|---:|---:|---:|---:|
| 0.1 / 0.9 | 10% | 0.140 A | 0.185 A | +0.045 |
| 0.2 / 0.8 | 20% | 0.180 A | 0.212 A | +0.032 |
| 0.5 / 0.5 | 50% | 0.300 A | 0.302 A | +0.002 |
| 0.8 / 0.2 | 80% | 0.420 A | 0.387 A | -0.034 |
| 0.9 / 0.1 | 90% | 0.460 A | 0.413 A | -0.047 |
| 1 / 9 | 10% | 0.140 A | 0.147 A | +0.007 |
| 9 / 1 | 90% | 0.460 A | 0.451 A | -0.009 |

The pattern is a fixed per-level timing overhead of roughly 0.1 ms, which
matters when the dwell is 0.1-0.9 ms. For accurate duty, use dwells of **1 ms
or more**; for short dwells, calibrate empirically.

## 6. Safety

- Do not enable **CV** directly across a bench supply without a series resistor
  or a low current limit; the load will try to pull the rail down.
- Start CC tests at low current and watch the source voltage for a collapse
  that indicates the supply's current limit.
- Keep the input off when changing wiring.
- Check the input polarity before enabling; the unit has reverse-polarity
  protection but do not rely on it.
- The `FUNC DYN` configuration persists after `input_off`; the input relay is
  the safe stop.
- The short simulation was only tested with the input off. Do not engage it
  under load without understanding the source's limits.

## 7. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| No reply to `*IDN?` | Wrong COM port, or another program holds it. Check `pyserial` `comports()`. |
| `ERR` on a level set | Wrong `FUNC` active - the driver selects it automatically. |
| `ERR` on `DYN:*:DWEL` | Value below 0.1 ms; the unit is ms, not seconds. |
| Voltage reads low with sense on | Sense leads open or reversed. |
| `MEAS:ALL?` returns `ERR` | Use `MEAS:ALL:INFO?`. |
| Command accepted but no effect | Check `FUNC?`; or the input is off (`INP?`). |
| Empty reply after `SYST:LOC` | The unit does not answer remote queries in local mode. Query `INP?` before returning to local. |
