#!/usr/bin/env python3
"""Health check for an OWON OEL1530.

Without --load, no source is needed; the input is switched briefly for the
relay and short tests and ends off. With --load gross loading errors, CR/CP and
dynamic-average behavior are also checked against a current-limited source
(12 V / 1 A is a safe starting point).

Exit code 0 if every check passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import statistics
import sys
import time

from owon_oel1530 import OwonError, OwonOEL1530, find_port

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name:<38} {detail}")


def sample(load: OwonOEL1530, seconds: float = 1.5, interval: float = 0.5):
    out = []
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(interval)
        out.append(load.measure())
    return out


def mean(values) -> float:
    return statistics.mean(values)


def no_source_checks(load: OwonOEL1530) -> None:
    print("== identity ==")
    idn = load.idn()
    check("IDN", idn.startswith("OWON,OEL1530,"), idn)

    print("\n== SCPI stress ==")
    t0 = time.monotonic()
    errors = 0
    for _ in range(50):
        try:
            load.query("*IDN?", wait=0.08)
            load.query("FUNC?", wait=0.08)
            load.query("MEAS:ALL:INFO?", wait=0.08)
        except Exception:
            errors += 1
    check("50 command triplets", errors == 0, f"{time.monotonic() - t0:.1f} s, {errors} errors")

    print("\n== setpoint round-trip ==")
    cases = {
        "CC": (load.set_current, [0.001, 0.01, 0.1, 1, 10, 30]),
        "CV": (load.set_voltage, [0.1, 1, 12, 100, 150]),
        "CR": (load.set_resistance, [0.1, 1, 100, 7500]),
        "CP": (load.set_power, [0.1, 1, 10, 300]),
    }
    for kind, (setter, values) in cases.items():
        for value in values:
            try:
                got = setter(value)
                err = abs(got - value) / value
                check(f"{kind} {value:g}", err < 0.01, f"readback {got:g}")
            except Exception as exc:
                check(f"{kind} {value:g}", False, str(exc))

    print("\n== dynamic configuration ==")
    for dwell in (0.1, 1.0, 1000.0):
        try:
            load.configure_dynamic(0.1, 0.5, high_dwell_ms=dwell, low_dwell_ms=dwell)
            info = load.get_dynamic()
            got = float(info["high_dwell_ms"])
            check(f"dwell {dwell:g} ms", abs(got - dwell) < 0.001, f"readback {got:g}")
        except Exception as exc:
            check(f"dwell {dwell:g} ms", False, str(exc))
    try:
        load.configure_dynamic(0.1, 0.5, high_dwell_ms=0.01, low_dwell_ms=0.01)
        check("0.01 ms rejected", False)
    except ValueError:
        check("0.01 ms rejected", True)

    print("\n== error handling ==")
    for cmd in ("MEAS:ALL?", "MODE CC"):
        try:
            load.query(cmd)
            check(f"{cmd} raises", False)
        except OwonError:
            check(f"{cmd} raises", True)
    try:
        load.set_current(999)
        check("out-of-range CC", False)
    except OwonError:
        check("out-of-range CC", True)

    print("\n== input relay and short ==")
    load.input_off()
    check("input off", load.input_state() == "OFF")
    load.input_on()
    check("input on", load.input_state() == "ON")
    load.input_off()
    check("input off again", load.input_state() == "OFF")
    check("short on", load.short(True) == "ON")
    check("short off", load.short(False) == "OFF")

    print("\n== remote/local ==")
    load.local()
    load.remote()
    check("local -> remote", load.idn().startswith("OWON"))

    load.set_current(0.05)
    load.set_function("CURR")
    load.input_off()
    check("final input off", load.input_state() == "OFF")


def load_checks(load: OwonOEL1530, max_current: float, soak: float) -> None:
    print("\n== loaded checks (source required) ==")
    load.input_off()
    open_circuit = load.measure()
    print("  source open-circuit:", open_circuit)
    if open_circuit.volts < 1.0:
        check("source present", False, f"{open_circuit.volts:.3f} V - enable the supply and check the leads")
        return

    for amps in sorted({0.1, 0.3, min(0.5, max_current), max_current}):
        if amps <= 0:
            continue
        load.set_current(amps)
        load.input_on()
        ms = sample(load)
        load.input_off()
        v = mean([m.volts for m in ms])
        i = mean([m.amps for m in ms])
        p = mean([m.watts for m in ms])
        err = abs(i - amps)
        check(f"CC {amps:g} A", err <= max(0.01, 0.02 * amps), f"{v:.3f} V {i:.3f} A {p:.3f} W")

    load.set_resistance(100)
    load.input_on()
    ms = sample(load)
    load.input_off()
    v = mean([m.volts for m in ms])
    i = mean([m.amps for m in ms])
    expected = v / 100.0
    check("CR 100 ohm", abs(i - expected) <= max(0.01, 0.03 * expected), f"{v:.3f} V {i:.3f} A")

    load.set_power(1.0)
    load.input_on()
    ms = sample(load)
    load.input_off()
    p = mean([m.watts for m in ms])
    check("CP 1 W", abs(p - 1.0) <= 0.1, f"{p:.3f} W")

    load.configure_dynamic(0.1, 0.5, high_dwell_ms=1.0, low_dwell_ms=1.0)
    load.input_on()
    ms = sample(load, 2.0)
    load.input_off()
    i = mean([m.amps for m in ms])
    check("dynamic 50% (1 ms)", abs(i - 0.3) <= 0.02, f"average {i:.3f} A")

    if soak > 0:
        print(f"\n== soak at {max_current:g} A for {soak:g} s ==")
        load.set_current(max_current)
        load.input_on()
        t0 = time.monotonic()
        vs, is_, errors = [], [], 0
        try:
            while time.monotonic() - t0 < soak:
                time.sleep(1.0)
                try:
                    m = load.measure()
                    vs.append(m.volts)
                    is_.append(m.amps)
                except Exception:
                    errors += 1
        finally:
            load.input_off()
        check("soak completed", errors == 0, f"{len(vs)} samples, {errors} errors")
        if vs:
            check("soak drift V", abs(vs[-1] - vs[0]) < 0.02, f"{vs[-1] - vs[0]:+.3f} V")
            check("soak drift I", abs(is_[-1] - is_[0]) < 0.02, f"{is_[-1] - is_[0]:+.3f} A")

    load.set_current(0.05)
    load.input_off()


def main() -> int:
    parser = argparse.ArgumentParser(description="OWON OEL1530 health check")
    parser.add_argument("--port", default=None, help="serial port (default: auto-detect)")
    parser.add_argument("--load", action="store_true", help="run loaded checks; requires a current-limited source")
    parser.add_argument("--max-current", type=float, default=0.8, help="highest CC step for loaded checks (A)")
    parser.add_argument("--soak", type=float, default=0.0, help="soak seconds at --max-current (0 = off)")
    args = parser.parse_args()

    port = args.port or find_port()
    if not port:
        print("No OWON USB-serial port found; pass --port COMx", file=sys.stderr)
        return 1

    print(f"port {port}")
    try:
        with OwonOEL1530(port) as load:
            load.remote()
            load.set_program("NORM")
            no_source_checks(load)
            if args.load:
                load_checks(load, args.max_current, args.soak)
            load.input_off()
            load.local()
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1

    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    for name, _, detail in failed:
        print(f"  FAILED: {name} {detail}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
