"""A known wiring gap must not hide a new failure in the same native test."""

from copy import deepcopy
import unittest
from xml.etree import ElementTree as ET

from tests.hardware.check_readiness import check_report


def example():
    root = ET.Element("testsuite", tests="3", failures="3", skipped="0", disabled="0")
    messages = [
        "[FAIL] Leak probe 1 must be configured as a pulled-up input\n"
        "Node 1 target BSP readiness: 1 failure(s)\n",
        "CMake Error at /tmp/my project/tests/hardware/check_node2_cutoff.cmake:5 (message):\n"
        "  Node 2 has no TIM1_BKIN route in the C542 pin map.  Verify an independent\n"
        "  cutoff for both timer banks.\n\n",
        "[FAIL] Missing independent logic-rail monitor for a 5070 mV test input\n"
        "[FAIL] Power brick enable pins must be initialized as outputs\n"
        "[FAIL] Ideal diode status must be initialized as a pulled-up input\n"
        "Node 3 target BSP readiness: 3 failure(s)\n",
    ]
    for node, output in enumerate(messages, 1):
        case = ET.SubElement(root, "testcase", name=f"target_bsp_node{node}", status="fail")
        ET.SubElement(case, "failure", message="Failed")
        ET.SubElement(case, "system-out").text = output
    return root


class TestReadinessReport(unittest.TestCase):
    def test_only_the_reviewed_gaps_may_remain(self):
        self.assertEqual(check_report(example(), "failure"), ["target_bsp_node1", "target_bsp_node2", "target_bsp_node3"])

    def test_resolving_a_gap_does_not_break_the_gate(self):
        root = example()
        for count, case in enumerate(root, 1):
            case.remove(case.find("failure"))
            case.set("status", "run")
            case.find("system-out").text = "" if count == 2 else f"Node {count} target BSP readiness passed\n"
            root.set("failures", str(3 - count))
            self.assertEqual(len(check_report(root, "failure" if count < 3 else "success")), 3 - count)

    def test_extra_or_replaced_assertion_is_a_regression(self):
        for prefix in ("[FAIL] The application owns CAN initialization", "AddressSanitizer: bad access"):
            for index in (0, 1, 2):
                with self.subTest(index=index, prefix=prefix):
                    root = example()
                    log = root[index].find("system-out")
                    log.text = prefix + "\n" + log.text
                    with self.assertRaisesRegex(ValueError, root[index].get("name")):
                        check_report(root, "failure")

    def test_a_different_cmake_error_or_a_crash_is_not_a_known_gap(self):
        for message in ("CMake Error: cannot read board project", "Segmentation fault", ""):
            root = example()
            root[1].find("system-out").text = message
            with self.subTest(message=message), self.assertRaises(ValueError):
                check_report(root, "failure")
        root = example()
        root[0].find("failure").set("message", "Timeout")
        with self.assertRaises(ValueError):
            check_report(root, "failure")

    def test_missing_duplicate_disabled_or_incomplete_cases_are_rejected(self):
        for mutation in (
            lambda root: root.remove(root[0]),
            lambda root: root.append(deepcopy(root[0])),
            lambda root: root[0].set("name", "target_bsp_node3"),
            lambda root: root[0].set("status", "notrun"),
            lambda root: ET.SubElement(root[2], "skipped"),
            lambda root: ET.SubElement(root[0], "error"),
            lambda root: root.set("failures", "2"),
            lambda root: root.set("disabled", "1"),
            lambda root: root.set("skipped", "1"),
        ):
            root = example()
            mutation(root)
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                check_report(root, "failure")

    def test_ctest_outcome_must_match_its_report(self):
        with self.assertRaises(ValueError):
            check_report(example(), "success")
        with self.assertRaises(ValueError):
            check_report(example(), "skipped")
