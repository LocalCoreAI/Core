"""Capture AMD clock, power, activity, and thermal samples with PolyStrata's ADL2 reader."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
from time import sleep

# AMD ADL_PMLOG_SENSORS enum. Report a reading only when the driver marks it supported.
SENSORS = {
    "core_clock_mhz": 1, "memory_clock_mhz": 2, "edge_c": 8, "memory_c": 9, "fan_rpm": 14,
    "gfx_activity_percent": 19, "memory_activity_percent": 20, "hotspot_c": 27,
    "throttle_flags": 35, "pcie_lanes": 41, "board_watts": 73,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--terminal", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--gpu", type=int, default=0)
    parser.add_argument("--samples", type=int, default=60)
    parser.add_argument("--interval", type=float, default=2)
    args = parser.parse_args()
    if sys.platform != "win32" or not 1 <= args.samples <= 3600 or not .5 <= args.interval <= 30:
        parser.error("Use Windows, 1–3600 samples and an interval of 0.5–30 seconds.")
    sys.path.insert(0, str(args.terminal.resolve()))
    from serve.telemetry import _AmdWin
    card = _AmdWin(args.gpu)
    try:
        if not card.ok():
            raise RuntimeError("The installed driver did not expose the selected AMD adapter.")
        card.read()  # the installed implementation handles initializing a driver's PMLog stream if necessary
        with args.output.open("x", encoding="utf-8") as output:
            for index in range(args.samples):
                frame = card._read_pmlog()
                row = {"utc": datetime.now(timezone.utc).isoformat(), "card": card.display_name,
                       "readings": {name: frame.sensors[sensor].value
                                    for name, sensor in SENSORS.items() if frame is not None
                                    and frame.sensors[sensor].supported}}
                output.write(json.dumps(row) + "\n")
                output.flush()
                if index + 1 < args.samples:
                    sleep(args.interval)
    finally:
        card.close()


if __name__ == "__main__":
    main()

