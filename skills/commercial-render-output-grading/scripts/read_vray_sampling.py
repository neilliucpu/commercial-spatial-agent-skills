"""Summarize V-Ray Standalone progressive sampling as observed in each frame log."""
import argparse
import codecs
import hashlib
import json
from pathlib import Path
import re


START_FRAME = re.compile(r"^Starting frame (-?\d+)\.?$")
STOP = re.compile(r"^Progressive rendering finished:\s*(.+)$")
LEVEL = re.compile(r"^Sampling level reached:\s*([0-9]+(?:\.[0-9]+)?) subdivs?\s*\((\d+) pass(?:es)?\)\.?$")
TIME = re.compile(r"^Frame took (\d+(?:\.\d+)?) s\.?$")
CLOSE = re.compile(r"^Closing log\s*-\s*(\d+) error\(s\),\s*(\d+) warning\(s\)\.?$")
WRITTEN = re.compile(r'^Successfully written image file "([^"]+)"\.?$')
LOG_PREFIX = re.compile(r"^\s*(?:\[[^\]\r\n]+\]\s*)*")


def read_log(path):
    data = path.read_bytes()
    encoding = "utf-16" if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else "utf-8-sig"
    runs = []
    run = None
    frame = None
    awaiting_banner = False
    for line in data.decode(encoding, errors="replace").splitlines():
        message = LOG_PREFIX.sub("", line).strip()
        header = message.startswith("V-Ray Standalone, version ")
        start = START_FRAME.fullmatch(message)
        closed = CLOSE.fullmatch(message)
        config = message.startswith('Reading configuration from "')
        if config or (header and not awaiting_banner) or (run is None and (start or closed)):
            run = {"frames": [], "log_close": None}
            runs.append(run)
            frame = None
        if config:
            awaiting_banner = True
        elif header or start or closed:
            awaiting_banner = False
        if start:
            frame = {"number": int(start[1]), "levels": [], "stop_reasons": [], "seconds": None, "written_images": []}
            run["frames"].append(frame)
        elif closed:
            run["log_close"] = {"errors": int(closed[1]), "warnings": int(closed[2])}
            run = frame = None
        elif frame is not None:
            if match := STOP.fullmatch(message):
                frame["stop_reasons"].append(match[1])
            elif match := LEVEL.fullmatch(message):
                frame["levels"].append({"subdivs": float(match[1]), "passes": int(match[2])})
            elif match := WRITTEN.fullmatch(message):
                frame["written_images"].append(match[1])
            elif match := TIME.fullmatch(message):
                frame["seconds"] = float(match[1])
                frame = None
    return {"log": str(path.resolve()), "sha256": hashlib.sha256(data).hexdigest(), "runs": runs}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", nargs="+", type=Path, help="One or more local V-Ray Standalone text logs")
    args = parser.parse_args()
    try:
        logs = [read_log(path) for path in args.log]
    except OSError as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(logs, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
