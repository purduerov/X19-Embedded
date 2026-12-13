import tempfile
import unittest
from pathlib import Path

from audit import config, static_analysis
from audit.collector import collect_all
from audit.static_analysis import (
    Warning,
    parse_tidy_line,
    run_clang_format,
    run_clang_tidy,
)
from audit.testutil import make_scratch, plant_unformatted

TIDY_LINE = ("drivers/src/x.c:12:5: warning: variable 'x' is uninitialized "
             "[bugprone-uninitialized]")

CLANG_FORMAT = config.resolve_tool("clang-format")
CLANG_TIDY = config.resolve_tool("clang-tidy")


class TestParse(unittest.TestCase):
    def test_parse_warning(self):
        w = parse_tidy_line(TIDY_LINE)
        self.assertEqual((w.file, w.check, w.message),
                         ("drivers/src/x.c", "bugprone-uninitialized",
                          "variable 'x' is uninitialized"))

    def test_parse_rejects_notes_errors_and_garbage(self):
        for s in ["drivers/src/x.c:1:1: note: see here",
                  "drivers/src/x.c:1:1: error: bad [x-y]",
                  "1 warning generated.", "garbage"]:
            self.assertIsNone(parse_tidy_line(s))


class _ScratchMixin:
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.env = make_scratch(self.tmp)


class TestFormat(_ScratchMixin, unittest.TestCase):
    @unittest.skipUnless(CLANG_FORMAT, "clang-format not available")
    def test_format_only_touches_root(self):
        rel = plant_unformatted(self.env.repo)
        original = (self.env.repo / rel).read_bytes()
        changed = run_clang_format([rel], self.env.repo, CLANG_FORMAT)
        self.assertEqual(changed, [rel])
        self.assertNotEqual((self.env.repo / rel).read_bytes(), original)

    @unittest.skipUnless(CLANG_FORMAT, "clang-format not available")
    def test_already_formatted_returns_empty(self):
        rel = "drivers/src/seed.c"
        (self.env.repo / rel).write_text("int seed(void) { return 0; }\n")
        self.assertEqual(run_clang_format([rel], self.env.repo, CLANG_FORMAT),
                         [])


class TestTidy(_ScratchMixin, unittest.TestCase):
    def test_missing_tool_returns_empty(self):
        self.assertEqual(
            run_clang_tidy(["drivers/src/seed.c"], self.env.repo,
                           {"clang-tidy": None}), [])

    @unittest.skipUnless(CLANG_TIDY, "clang-tidy not available")
    def test_real_tidy_finds_planted_bug_relative_path(self):
        probe = "drivers/src/probe.c"
        (self.env.repo / probe).write_text(
            "int probe(int n) {\n    int x;\n    if (n) x = 1;\n"
            "    return x;\n}\n")
        warnings = run_clang_tidy([probe], self.env.repo,
                                  {"clang-tidy": CLANG_TIDY})
        self.assertTrue(warnings)
        self.assertTrue(all(w.file == probe for w in warnings))
        self.assertTrue(all(w.check and w.message for w in warnings))


class TestCollector(_ScratchMixin, unittest.TestCase):
    def test_collect_all_repo_param(self):
        (self.env.repo / "drivers" / "src" / "a.c").write_text("int a;\n")
        (self.env.repo / "drivers" / "src" / "main.c").write_text(
            "int main(void){return 0;}\n")
        (self.env.repo / "drivers" / "src" / "sub").mkdir()
        (self.env.repo / "drivers" / "src" / "sub" / "b.h").write_text("int b;\n")
        self.assertEqual(
            collect_all(self.env.repo),
            ["drivers/src/a.c", "drivers/src/seed.c", "drivers/src/sub/b.h"])

    def test_default_repo_is_real(self):
        files = collect_all()
        self.assertTrue(files)
        self.assertFalse(any(f.endswith("main.c") for f in files))

    def test_vendor_code_is_excluded(self):
        """Vendored third-party code (tests/vendor/) must never be audited.

        Unity (tests/vendor/unity) is upstream code the project does not
        own; its signed-char/enum/style patterns are noise the audit cannot
        act on -- you never patch a vendored dependency. Leaving it in scope
        floods the warning report with unfixable findings.
        """
        files = collect_all()
        leaked = [f for f in files if f.startswith("tests/vendor/")]
        self.assertFalse(
            leaked,
            f"vendored files leaked into audit scope: {leaked[:3]}")


class TestIncludeFlags(unittest.TestCase):
    """clang-tidy must be given -I paths for the repo's header roots.

    Regression: run_clang_tidy used to pass no -I flags, so clang-tidy hit
    a fatal 'file not found' on the first project/vendor include and stopped
    parsing -- silently analyzing almost nothing (the audit looked clean
    while most files were never really parsed).
    """

    ROOTS = (
        "drivers/include",
        "shared/include",
        "services/include",
        "nodes/nodeA/Core/Inc",
        "nodes/nodeA/Drivers/CMSIS/Include",
        "tests/mocks",
        "tests/vendor/unity",
    )

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_include_flags_cover_every_header_root(self):
        for rel in self.ROOTS:
            (self.repo / rel).mkdir(parents=True, exist_ok=True)
        flags = static_analysis._include_flags(self.repo)
        self.assertTrue(all(f.startswith("-I") for f in flags))
        resolved = {f[len("-I"):] for f in flags}
        for rel in self.ROOTS:
            self.assertIn(str(self.repo / rel), resolved,
                          f"no -I flag for header root {rel!r}")