"""Check the public header index without consulting Git or build products."""

from pathlib import Path
import tempfile
import unittest

from tools.gen_repo_map import build_repo_map


class TestRepoMap(unittest.TestCase):
    def render(self, header):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            include = root / "shared/include"
            include.mkdir(parents=True)
            (include / "board.h").write_text(header, encoding="utf-8")
            return build_repo_map(root)

    def test_index_includes_long_wrapped_declarations_and_pointer_returns(self):
        header = """
        typedef struct board board_t;
        typedef bool (*read_fn)(int pin);
        const board_t *board_get(void);
        extern int read_board(const board_t *board, /* includes the callback */
                              unsigned port, unsigned pin, int *value,
                              read_fn callback, unsigned timeout_ms);
        """
        result = self.render(header)
        self.assertIn("const board_t *board_get(void);", result)
        self.assertIn("int read_board(const board_t *board, unsigned port, unsigned pin, "
                      "int *value, read_fn callback, unsigned timeout_ms);", result)
        self.assertRegex(result, r"(?m)^- Types: .*`read_fn`")
        self.assertNotIn("includes the callback", result)

    def test_inline_wrappers_are_visible_but_their_bodies_and_macros_are_not(self):
        header = r'''
        #ifdef __cplusplus
        extern "C" {
        #endif
        #define API(name) \
            void fake_api(int arg);
        // int comment(void);
        static inline bool can_receive(
            int *id)
        {
            char brace = '}';
            const char *msg = "{;}";
            extern void private_call(void);
            return read_frame(id);
        }
        typedef struct {
            void (*internal)(int pin);
        } ops_t;
        void after_wrapper(void);
        #ifdef __cplusplus
        }
        #endif
        '''
        result = self.render(header)
        self.assertIn("bool can_receive(int *id);", result)
        self.assertIn("void after_wrapper(void);", result)
        for private in ("fake_api", "comment(", "private_call", "read_frame", "internal"):
            self.assertNotIn(private, result)

    def test_a_header_with_sixteen_codecs_keeps_the_last_one(self):
        lines = [f"void codec_{i}(int arg);" for i in range(16)]
        result = self.render("\n".join([*lines, lines[0]]))
        self.assertEqual(result.count("void codec_"), 16)
        self.assertEqual(result.count(lines[0]), 1)
        self.assertIn(lines[-1], result)
