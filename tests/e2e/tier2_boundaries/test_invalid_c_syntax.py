"""Tier 2 Boundary & Corner Cases: Invalid C Syntax & Compilation Failures.

Tests compiler diagnostic reporting and error handling when scratch C files contain
syntax errors, missing symbols, or preprocessor errors.
"""

from __future__ import annotations

import unittest

from tests.e2e.e2e_context import (
    MISSING_APP_MAIN_C,
    PREPROCESSOR_ERROR_C,
    SYNTAX_ERROR_C,
    run_rov_cli,
    temp_scratch_file,
)


class TestInvalidCSyntax(unittest.TestCase):
    """Verify clean compilation failures when invalid C code is provided."""

    def check_compile_error(self, content, diagnostic):
        with temp_scratch_file(content) as scratch:
            result = run_rov_cli(["build", str(scratch), "-b", "f411"])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(diagnostic, result.stderr + result.stdout)

    def test_invalid_syntax_c_file_compilation_fails(self):
        self.check_compile_error(SYNTAX_ERROR_C, "error:")

    def test_missing_app_main_symbol_link_fails(self):
        self.check_compile_error(MISSING_APP_MAIN_C, "undefined reference to")

    def test_preprocessor_error_directive_aborts_compilation(self):
        self.check_compile_error(PREPROCESSOR_ERROR_C, "Deliberate preprocessor compilation failure")

    def test_empty_c_file_rejected_by_compiler(self):
        self.check_compile_error("", "empty translation unit")

    def test_cli_reports_compiler_diagnostics_on_syntax_error(self):
        """Verify: rov CLI surfaces GCC diagnostic output on build failure."""
        with temp_scratch_file(SYNTAX_ERROR_C) as scratch:
            res = run_rov_cli(["build", "-f", str(scratch), "-b", "f411"])
            self.assertNotEqual(res.returncode, 0)
            combined = res.stderr + res.stdout
            self.assertTrue(
                "error:" in combined or "failed" in combined.lower(),
                f"CLI must report compiler diagnostic error, got:\n{combined}",
            )


if __name__ == "__main__":
    unittest.main()
