"""site/auditor.js and scripts/audit.py report the same rule, line, and severity."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import audit  # noqa: E402

NODE = shutil.which("node")

JS = r"""
const fs = require("fs");
const vm = require("vm");
const spec = JSON.parse(fs.readFileSync(0, "utf8"));
const sandbox = {};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.env.AUDITOR, "utf8"), sandbox);
const result = sandbox.PremiumTasteAudit.auditCode(spec.text, spec.label, {allowFonts: spec.allowFonts || []});
const slim = result.findings.map(function (finding) {
  return {rule: finding.rule, line: finding.line, severity: finding.severity};
});
process.stdout.write(JSON.stringify(slim));
"""

CASES = {
    "empower": ("<p>This product will empower every team.</p>\n", "copy.html", []),
    "families": (
        '.a { font-family: "IBM Plex Sans", sans-serif; }\n.b { font-family: "ibm plex sans", sans-serif; }\n',
        "type.css",
        [],
    ),
    "contrast": (
        ":root { --ink: #ffffff; --paper: #ffffff; }\n"
        ".hex { color: #ffffffff; background: #ffffff; }\n"
        ".rgb { color: rgb(255, 255, 255); background-color: rgba(255, 255, 255, 0.9); }\n"
        ".hsl { color: hsl(0, 0%, 100%); background: hsl(0 0% 100%); }\n"
        ".var { color: var(--ink); background: var(--paper); }\n",
        "contrast.css",
        [],
    ),
    "htmlFor": (
        '<label htmlFor="email">Email</label>\n<input id="email" placeholder="name@studio.test" />\n',
        "form.jsx",
        [],
    ),
    "quoted-gt": (
        '<div class="actions">\n  <a class="btn" title="next > item">One</a>\n  <a class="btn">Two</a>\n</div>\n',
        "actions.html",
        [],
    ),
    "nested": (
        '<div class="actions">\n  <div class="card">\n    <a class="btn">One</a>\n  </div>\n  <a class="btn">Two</a>\n</div>\n',
        "nested.html",
        [],
    ),
    "unlock": (
        '<script>\nconst pitch = "unlock your potential";\n</script>\n<p>unlock the kiln schedule</p>\n',
        "copy.html",
        [],
    ),
    "ignore": (
        "/* header\n   still a comment */\n.bad { color: #ffffff; background-color: #ffffff; } /* taste-ignore: color.contrast */\n",
        "ignored.css",
        [],
    ),
    "css-div": (
        '/* <div class="actions"> */\n.bad { color: #ffffff; background: #ffffff; }\n',
        "widget.css",
        [],
    ),
    "allow": ("body { font-family: Inter, sans-serif; }\n", "face.css", ["Inter"]),
    "unquoted-attrs": (
        "<label for=email>Email</label>\n"
        "<input id=email placeholder=name@studio.test />\n"
        "<div class=actions>\n"
        "  <a class=btn>One</a>\n"
        "  <a class=btn>Two</a>\n"
        "</div>\n",
        "unquoted.html",
        [],
    ),
    "uppercase-closing-div": (
        '<div class="actions">\n'
        '  <div class="inner">\n'
        '    <a class="btn">One</a>\n'
        "  </DIV>\n"
        '  <a class="btn">Two</a>\n'
        "</DIV>\n",
        "upper.html",
        [],
    ),
    "duplicate-onclick-and-script-lines": (
        '<script>\nconst s = \'<div onclick="go()">x</div>\';\nconst t = "<table>";\n</script>\n'
        '<div onclick="go()">First</div>\n'
        '<div onclick="go()">Second</div>\n'
        "<table><tr><td>1</td></tr></table>\n"
        '<span class="uppercase">One</span>\n'
        '<span class="uppercase">Two</span>\n',
        "lines.html",
        [],
    ),
    "non-markup-extension": (
        '<p>This will unlock your workflow.</p>\n<div onclick="go()">x</div>\n',
        "notes.txt",
        [],
    ),
}


@unittest.skipUnless(NODE, "node is required to execute site/auditor.js")
class AuditorParityTests(unittest.TestCase):
    def findings(self, text: str, label: str, allow: list[str]) -> list[dict]:
        python = [
            {"rule": item.rule, "line": item.line, "severity": item.severity}
            for item in audit.audit_text(text, label, allow_fonts=set(allow))
        ]
        proc = subprocess.run(
            [NODE, "-e", JS],
            input=json.dumps({"text": text, "label": label, "allowFonts": allow}).encode(),
            capture_output=True,
            check=False,
            env={**os.environ, "AUDITOR": str(ROOT / "site" / "auditor.js")},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        javascript = json.loads(proc.stdout.decode())
        self.assertEqual(javascript, python)
        return python

    def test_shared_snippets_match(self) -> None:
        for name, (text, label, allow) in CASES.items():
            with self.subTest(name=name):
                self.findings(text, label, allow)

    def test_allow_font_removes_the_costume_finding(self) -> None:
        blocked = self.findings(CASES["allow"][0], "face.css", [])
        allowed = self.findings(CASES["allow"][0], "face.css", ["Inter"])
        self.assertIn("type.avoid-tells", [item["rule"] for item in blocked])
        self.assertNotIn("type.avoid-tells", [item["rule"] for item in allowed])

    def test_warning_only_snippet_sets_passed_true_in_auditor_js(self) -> None:
        proc = subprocess.run(
            [
                NODE,
                "-e",
                (
                    'const fs = require("fs"), vm = require("vm");'
                    'const s = {}; vm.createContext(s);'
                    'vm.runInContext(fs.readFileSync(process.env.AUDITOR, "utf8"), s);'
                    'const r = s.PremiumTasteAudit.auditCode("a { color: #4f46e5; }\\n", "warn.css");'
                    'process.stdout.write(JSON.stringify({passed: r.passed, errorCount: r.errorCount, len: r.findings.length}));'
                ),
            ],
            capture_output=True,
            text=True,
            check=True,
            env={**os.environ, "AUDITOR": str(ROOT / "site" / "auditor.js")},
        )
        out = json.loads(proc.stdout)
        self.assertTrue(out["passed"])
        self.assertEqual(out["errorCount"], 0)
        self.assertEqual(out["len"], 1)

    def test_format_inline_prose_handles_all_bold_strings_in_site_data(self) -> None:
        script = r"""
const fs = require("fs");
const vm = require("vm");
const appSrc = fs.readFileSync(process.env.APP_JS, "utf8");
const escapeMatch = appSrc.match(/function escapeHtml\([\s\S]*?\n  \}/);
const formatMatch = appSrc.match(/function formatInlineProse\([\s\S]*?\n  \}/);
const sandbox = { window: {} };
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.env.DATA_JS, "utf8"), sandbox);
vm.runInContext(escapeMatch[0] + "\n" + formatMatch[0], sandbox);
const data = sandbox.window.PREMIUM_TASTE_DATA;
const all = [];
for (const r of data.references || []) all.push(r.summary, ...(r.steal || []), ...(r.avoid || []));
for (const p of data.patterns || []) all.push(p.summary, ...(p.layout || []), ...(p.states || []), ...(p.refuse || []), ...(p.litmus || []));
let boldInputs = 0, strongOutputs = 0, bad = [];
for (const s of all) {
  if (typeof s !== "string") continue;
  const bm = s.match(/\*\*[^*]+\*\*/g);
  if (bm) boldInputs += bm.length;
  const html = sandbox.formatInlineProse(s);
  const sm = html.match(/<strong>[^<]+<\/strong>|<strong><code>[^<]+<\/code><\/strong>/g);
  if (sm) strongOutputs += sm.length;
  if (html.includes("*") || /<em>\s*,\s*<\/em>/.test(html)) bad.push({ s, html });
}
process.stdout.write(JSON.stringify({ boldInputs, strongOutputs, bad }));
"""
        proc = subprocess.run(
            [NODE, "-e", script],
            capture_output=True,
            text=True,
            check=True,
            env={
                **os.environ,
                "APP_JS": str(ROOT / "site" / "app.js"),
                "DATA_JS": str(ROOT / "site" / "data.js"),
            },
        )
        out = json.loads(proc.stdout)
        self.assertGreaterEqual(out["boldInputs"], 23)
        self.assertEqual(out["bad"], [])


if __name__ == "__main__":
    unittest.main()
