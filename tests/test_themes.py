"""Guard the color boundary even when plugin tests do not visit a new row."""
from pathlib import Path
import json
import re
import unittest

from skills.muster import muster


HOOKS = Path(__file__).resolve().parents[1] / "hooks"


class PaneThemes(unittest.TestCase):
    def test_doctor_and_pane_share_the_custom_theme_contract(self):
        source = (HOOKS / "theme.ts").read_text(encoding="utf-8")
        inks = source.split("const inks = [")[1].split("] as const")[0]
        defaults = source.split("const defaults = {")[1].split("} as const")[0]
        self.assertEqual(set(re.findall(r"'(\w+)'", inks)), muster.THEME_COLORS)
        self.assertEqual(set(re.findall(r"^  (\w+):", defaults, re.M)), muster.THEME_TOKENS)
        for name, states in muster.THEME_STATES.items():
            styles = defaults
            if name != "default":
                styles += source.split(f"  {name}: {{")[1].split("\n  },")[0]
            colors = dict(re.findall(r"(\w+): \{ color: '(\w+)'", styles))
            self.assertEqual({role: colors[role] for role in states}, states, name)

    def test_example_themes_pass_validation(self):
        config = json.loads((HOOKS.parent / "examples/config.example.json").read_text(encoding="utf-8"))
        for name, definition in config["themes"].items():
            self.assertIsNone(muster.theme_problem(definition), name)

    def test_only_the_theme_module_sets_colors(self):
        raw = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|hsl)a?\(|\\(?:x1b|u001b|033)\[")
        paint = re.compile(r"""\b(?:\w*[Cc]olor|inverse)\b['"]?\s*[=:]|\b(?:dimColor|inverse)\b(?=[\s/>},])""")
        for path in HOOKS.rglob("*"):
            if path.suffix not in {".ts", ".tsx", ".js", ".jsx", ".mts", ".cts", ".mjs", ".cjs"}:
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if line.lstrip().startswith("//"):
                    continue
                where = f"{path.name}:{number}"
                self.assertNotRegex(line, raw, f"{where} must use named theme keys")
                if path != HOOKS / "theme.ts":
                    self.assertNotRegex(line, paint, f"{where} must use hooks/theme.ts tokens")
