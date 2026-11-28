#!/usr/bin/env python3
"""OWON OEL1530 programmable DC electronic load - SCPI driver.

Command reference: OWON *OEL15&30 Series SCPI Programming Manual*.
The manual and firmware differ in several places; the driver works around them:

* The dynamic-mode dwell unit is milliseconds in the firmware, although the
  manual says seconds. Minimum dwell is 0.1 ms, which is the advertised 5 kHz.
* ``MODE`` is the test-program selector (NORM/OCP/OPP/BATTERY), not the
  CC/CV/CR/CP operating mode. Use ``FUNC`` for that.
* ``MEAS:ALL?`` returns ``ERR``; use ``MEAS:ALL:INFO?``.
* ``DYN:SLEW?`` returns an empty reply; query RISE and FALL separately.

Remote sense must only be enabled when the sense leads are connected at the
DUT. With open sense leads the load reports a false low voltage.
"""

from __future__ import annotations

import argparse
import time
from dataclasses import dataclass

import serial
from serial.tools import list_ports

__version__ = "1.0.0"
__all__ = ["OwonOEL1530", "Measurement", "OwonError", "find_port"]

FUNCTIONS = {
    "CURR": "current",
    "VOLT": "voltage",
    "RES": "resistance",
    "POW": "power",
    "DYN": "dynamic",
}

MIN_DWELL_MS = 0.1


def find_port() -> str | None:
    """Find an OWON OEL1530 by querying CH340 serial ports.

    Other CH340 devices, including the OWON SPE6053, may also be attached. Only
    a port whose ``*IDN?`` reply starts with ``OWON,OEL1530`` is returned.
    """
    for port in list_ports.comports():
        text = f"{port.device} {port.description} {port.manufacturer or ''}".upper()
        if port.vid != 0x1A86 and "CH340" not in text and "OWON" not in text:
            continue
        try:
            with serial.Serial(port.device, 115200, timeout=0.6) as link:
                link.reset_input_buffer()
                link.write(b"*IDN?\n")
                time.sleep(0.25)
                reply = link.read_all().decode(errors="replace").strip()
            if reply.upper().startswith("OWON,OEL1530"):
                return port.device
        except Exception:
            continue
    return None


class OwonError(RuntimeError):
    """The instrument rejected a command, or the link is not open."""


@dataclass(frozen=True)
class Measurement:
    volts: float
    amps: float
    watts: float
    flags: tuple[str, ...] = ()


class OwonOEL1530:
    """Minimal, verified driver for the OWON OEL1530."""

    def __init__(self, port: str, baud: int = 115200, timeout: float = 0.6) -> None:
        self.port = port
        self.baud = baud
        self.timeout = timeout
        self._ser: serial.Serial | None = None

    def open(self) -> "OwonOEL1530":
        self._ser = serial.Serial(
            self.port, self.baud, timeout=self.timeout, write_timeout=1.0
        )
        time.sleep(0.2)
        self._ser.reset_input_buffer()
        return self

    def close(self) -> None:
        if self._ser is not None and self._ser.is_open:
            self._ser.close()
        self._ser = None

    def __enter__(self) -> "OwonOEL1530":
        return self.open()

    def __exit__(self, *_exc: object) -> None:
        # Leaving the block must not leave the load sinking current.
        try:
            if self._ser is not None and self._ser.is_open:
                try:
                    self.input_off()
                except Exception:
                    pass
                try:
                    self.local()
                except Exception:
                    pass
        finally:
            self.close()

    @property
    def ser(self) -> serial.Serial:
        if self._ser is None or not self._ser.is_open:
            raise OwonError("serial port is not open")
        return self._ser

    def query(self, cmd: str, wait: float = 0.15) -> str:
        """Send one command or query and return the reply (may be empty)."""
        self.ser.reset_input_buffer()
        self.ser.write((cmd + "\n").encode())
        time.sleep(wait)
        reply = self.ser.read_all().decode(errors="replace").strip()
        if reply.upper() == "ERR":
            raise OwonError(f"{cmd}: ERR")
        return reply

    def write(self, cmd: str) -> str:
        return self.query(cmd)

    def idn(self) -> str:
        return self.query("*IDN?")

    def remote(self) -> None:
        self.write("SYST:REM")

    def local(self) -> None:
        self.write("SYST:LOC")

    def set_program(self, program: str = "NORM") -> None:
        """Test program: NORM, OCP, OPP or BATTERY."""
        program = program.upper()
        if program not in {"NORM", "OCP", "OPP", "BATTERY"}:
            raise ValueError(f"unknown program {program!r}")
        self.write(f"MODE {program}")

    def get_program(self) -> str:
        return self.query("MODE?")

    def set_function(self, func: str) -> str:
        """Select CURR, VOLT, RES, POW or DYN and verify it took."""
        func = func.upper()
        if func not in FUNCTIONS:
            raise ValueError(f"unknown function {func!r}")
        self.write(f"FUNC {func}")
        got = self.get_function()
        if got != FUNCTIONS[func]:
            raise OwonError(f"FUNC {func}: readback {got!r}")
        return got

    def get_function(self) -> str:
        return self.query("FUNC?").lower()

    def input_on(self) -> None:
        self.write("INP 1")

    def input_off(self) -> None:
        self.write("INP 0")

    def input_state(self) -> str:
        return self.query("INP?").upper()

    def short(self, on: bool) -> str:
        """Engage the short simulation and return the readback state."""
        self.write(f"INP:SHOR {1 if on else 0}")
        return self.get_short()

    def get_short(self) -> str:
        return self.query("INP:SHOR?").upper()

    def set_current(self, amps: float, select: bool = True) -> float:
        if select:
            self.set_function("CURR")
        self.write(f"CURR {amps:.6f}")
        return float(self.query("CURR?"))

    def get_current(self) -> float:
        return float(self.query("CURR?"))

    def set_voltage(self, volts: float, select: bool = True) -> float:
        if select:
            self.set_function("VOLT")
        self.write(f"VOLT {volts:.6f}")
        return float(self.query("VOLT?"))

    def get_voltage(self) -> float:
        return float(self.query("VOLT?"))

    def set_resistance(self, ohms: float, select: bool = True) -> float:
        if select:
            self.set_function("RES")
        self.write(f"RES {ohms:.6f}")
        return float(self.query("RES?"))

    def get_resistance(self) -> float:
        return float(self.query("RES?"))

    def set_power(self, watts: float, select: bool = True) -> float:
        if select:
            self.set_function("POW")
        self.write(f"POW {watts:.6f}")
        return float(self.query("POW?"))

    def get_power(self) -> float:
        return float(self.query("POW?"))

    def measure(self) -> Measurement:
        """Return V, I, P and the trailing status flags.

        The instrument returns ``V,I,P,flag,flag,flag`` for
        ``MEAS:ALL:INFO?``. ``MEAS:ALL?`` returns ERR on this firmware.
        """
        parts = self.query("MEAS:ALL:INFO?").split(",")
        if len(parts) < 3:
            raise OwonError(f"unexpected measurement reply: {parts!r}")
        return Measurement(
            volts=float(parts[0]),
            amps=float(parts[1]),
            watts=float(parts[2]),
            flags=tuple(p.strip() for p in parts[3:]),
        )

    def measure_voltage(self) -> float:
        return float(self.query("MEAS:VOLT?"))

    def measure_current(self) -> float:
        return float(self.query("MEAS:CURR?"))

    def measure_power(self) -> float:
        return float(self.query("MEAS:POW?"))

    def set_remote_sense(self, on: bool) -> str:
        """Only enable this with the sense leads connected at the DUT."""
        self.write(f"SYST:SENS {1 if on else 0}")
        return self.get_remote_sense()

    def get_remote_sense(self) -> str:
        return self.query("SYST:SENS?").upper()

    def set_protection(self, kind: str, value: float) -> float:
        kind = kind.upper()
        if kind not in {"CURR", "VOLT", "POW"}:
            raise ValueError(f"unknown protection {kind!r}")
        self.write(f"{kind}:PROT {value:.6f}")
        return self.get_protection(kind)

    def get_protection(self, kind: str) -> float:
        kind = kind.upper()
        return float(self.query(f"{kind}:PROT?"))

    def configure_dynamic(
        self,
        low: float,
        high: float,
        high_dwell_ms: float = 0.1,
        low_dwell_ms: float = 0.1,
        slew_rise: float = 2.0,
        slew_fall: float = 2.0,
        mode: str = "CONT",
    ) -> None:
        """Program dynamic CC. Dwells are milliseconds (firmware, not manual)."""
        if high_dwell_ms < MIN_DWELL_MS or low_dwell_ms < MIN_DWELL_MS:
            raise ValueError(f"dwell must be >= {MIN_DWELL_MS} ms")
        mode = mode.upper()
        if mode not in {"CONT", "PULS"}:
            raise ValueError("mode must be CONT or PULS")
        if high < low:
            raise ValueError("high must be >= low")

        self.set_function("DYN")
        self.write(f"DYN:MODE {mode}")
        self.write(f"DYN:HIGH {high:.6f}")
        self.write(f"DYN:LOW {low:.6f}")
        self.write(f"DYN:HIGH:DWEL {high_dwell_ms:.6f}")
        self.write(f"DYN:LOW:DWEL {low_dwell_ms:.6f}")
        self.write(f"DYN:SLEW:RISE {slew_rise:.6f}")
        self.write(f"DYN:SLEW:FALL {slew_fall:.6f}")

    def get_dynamic(self) -> dict[str, str]:
        return {
            "function": self.get_function(),
            "mode": self.query("DYN:MODE?"),
            "high": self.query("DYN:HIGH?"),
            "low": self.query("DYN:LOW?"),
            "high_dwell_ms": self.query("DYN:HIGH:DWEL?"),
            "low_dwell_ms": self.query("DYN:LOW:DWEL?"),
            "slew_rise": self.query("DYN:SLEW:RISE?"),
            "slew_fall": self.query("DYN:SLEW:FALL?"),
        }

    def load_constant(
        self, kind: str, value: float, seconds: float, interval: float = 0.5
    ) -> list[Measurement]:
        """Set a constant mode, enable the input, sample, and always turn off."""
        kind = kind.upper()
        setters = {
            "CC": self.set_current,
            "CV": self.set_voltage,
            "CR": self.set_resistance,
            "CP": self.set_power,
        }
        if kind not in setters:
            raise ValueError("kind must be CC, CV, CR or CP")
        setters[kind](value)
        out: list[Measurement] = []
        self.input_on()
        try:
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                time.sleep(interval)
                out.append(self.measure())
        finally:
            self.input_off()
        return out

    def load_dynamic(self, seconds: float, interval: float = 0.5) -> list[Measurement]:
        """Enable a previously configured dynamic setup, sample, then turn off."""
        out: list[Measurement] = []
        self.input_on()
        try:
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                time.sleep(interval)
                out.append(self.measure())
        finally:
            self.input_off()
        return out


def _fmt(meas: Measurement) -> str:
    flags = ",".join(meas.flags)
    return f"{meas.volts:8.3f} V  {meas.amps:8.3f} A  {meas.watts:8.3f} W  {flags}"


def main() -> None:
    parser = argparse.ArgumentParser(description="OWON OEL1530 SCPI driver and test CLI")
    parser.add_argument("--port", default=None, help="serial port, e.g. COM7 or /dev/ttyUSB0 (default: auto-detect)")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("id")
    sub.add_parser("status")

    for name in ("cc", "cv", "cr", "cp"):
        p = sub.add_parser(name)
        p.add_argument("value", type=float)
        p.add_argument("--seconds", type=float, default=2.0)

    p = sub.add_parser("dyn")
    p.add_argument("low", type=float)
    p.add_argument("high", type=float)
    p.add_argument("--high-ms", type=float, default=0.1)
    p.add_argument("--low-ms", type=float, default=0.1)
    p.add_argument("--seconds", type=float, default=3.0)
    p.add_argument("--mode", default="CONT", choices=("CONT", "PULS"))

    p = sub.add_parser("sense")
    p.add_argument("state", choices=("on", "off"))

    sub.add_parser("off")

    args = parser.parse_args()

    port = args.port or find_port()
    if not port:
        parser.error("no OWON USB-serial port found; pass --port COMx")

    with OwonOEL1530(port) as load:
        load.remote()
        try:
            if args.cmd == "id":
                print(load.idn())

            elif args.cmd == "status":
                print(load.idn())
                print("function  ", load.get_function())
                print("program   ", load.get_program())
                print("input     ", load.input_state())
                print("sense     ", load.get_remote_sense())
                print("measure   ", _fmt(load.measure()))
                print("limits    ",
                      f"V {load.get_protection('VOLT')} V",
                      f"I {load.get_protection('CURR')} A",
                      f"P {load.get_protection('POW')} W")

            elif args.cmd in {"cc", "cv", "cr", "cp"}:
                if args.cmd == "cv":
                    print("CV mode: the load will try to pull the source down.")
                    print("Use a series resistor or a current-limited supply.")
                for m in load.load_constant(args.cmd.upper(), args.value, args.seconds):
                    print(_fmt(m))

            elif args.cmd == "dyn":
                load.configure_dynamic(
                    args.low, args.high,
                    high_dwell_ms=args.high_ms,
                    low_dwell_ms=args.low_ms,
                    mode=args.mode,
                )
                print("dynamic:", load.get_dynamic())
                for m in load.load_dynamic(args.seconds):
                    print(_fmt(m))

            elif args.cmd == "sense":
                print("sense:", load.set_remote_sense(args.state == "on"))

            elif args.cmd == "off":
                load.input_off()
                print("input:", load.input_state())
        finally:
            try:
                load.input_off()
            except Exception:
                pass
            try:
                load.local()
            except Exception:
                pass


if __name__ == "__main__":
    main()
