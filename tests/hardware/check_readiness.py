"""Fail CI on new board-contract failures while keeping the raw CTest result visible."""

import argparse
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET


# Match individual assertions. A failing executable can report several
# problems, including a new software regression alongside a known gap.
BOARD_GAPS = {
    "target_bsp_node1": {
        "Leak probe 0 must be configured as a pulled-up input",
        "Leak probe 1 must be configured as a pulled-up input",
        "Emergency cutoff must be configured as an output",
    },
    "target_bsp_node3": {
        "Missing independent logic-rail monitor for a 5070 mV test input",
        "Power brick enable pins must be initialized as outputs",
        "Ideal diode status must be initialized as a pulled-up input",
    },
}
CUTOFF = "target_bsp_node2"
CUTOFF_GAP = re.compile(
    r"CMake Error at (?:.*[/\\])?check_node2_cutoff\.cmake:\d+ \(message\): "
    r"Node 2 has no TIM1_BKIN route in the C542 pin map\. Verify an independent cutoff for both timer banks\."
)


def _known_failure(name: str, output: str) -> bool:
    if name == CUTOFF:
        return CUTOFF_GAP.fullmatch(" ".join(output.split())) is not None
    if name not in BOARD_GAPS:
        return False
    lines = output.strip().splitlines()
    failures = lines[:-1]
    allowed = {f"[FAIL] {message}" for message in BOARD_GAPS[name]}
    return bool(failures) and (
        lines[-1] == f"Node {name[-1]} target BSP readiness: {len(failures)} failure(s)"
        and len(set(failures)) == len(failures) and set(failures) <= allowed
    )


def check_report(suite: ET.Element, outcome: str) -> list[str]:
    """Check the complete CTest JUnit file and the step result independently."""
    cases = suite.findall("testcase")
    names = {case.get("name", "") for case in cases}
    if (suite.tag != "testsuite" or suite.get("tests") != str(len(cases))
            or len(names) != len(cases) or not (set(BOARD_GAPS) | {CUTOFF}) <= names
            or not all(name.startswith("target_bsp_") for name in names)):
        raise ValueError("Missing, duplicate or unexpected board test in the CTest report")
    for key in ("errors", "disabled", "skipped"):
        if suite.get(key, "0") != "0":
            raise ValueError(f"CTest reports {key}={suite.get(key)}")

    gaps = []
    for case in cases:
        name = case.attrib["name"]
        status = case.get("status")
        failures = case.findall("failure")
        output = case.findtext("system-out", "")
        if case.find("skipped") is not None or case.find("error") is not None:
            raise ValueError(f"{name} skipped or errored")
        if status == "run" and not failures and "[FAIL]" not in output and "CMake Error" not in output:
            continue
        if (status != "fail" or len(failures) != 1 or failures[0].get("message") != "Failed"
                or not _known_failure(name, output)):
            raise ValueError(f"{name} has an unrecognized result. Inspect the preceding CTest output.")
        gaps.append(name)
    if suite.get("failures") != str(len(gaps)) or outcome != ("failure" if gaps else "success"):
        raise ValueError("CTest outcome and board test report disagree")
    return gaps


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--outcome", required=True, choices=("success", "failure"))
    args = parser.parse_args()
    try:
        gaps = check_report(ET.parse(args.report).getroot(), args.outcome)
    except (OSError, ValueError, ET.ParseError) as exc:
        print(f"Board test regression check failed. {exc}", file=sys.stderr)
        return 1
    if gaps:
        print(f"Known failures remain in {', '.join(gaps)}.")
    print("No new board test failures. These checks cannot establish electrical readiness.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
