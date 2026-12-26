from __future__ import annotations

import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts import estudio


class StudyGuideTests(unittest.TestCase):
    def test_all_domains_have_a_question_and_folded_solution(self):
        page = estudio.build()
        cases = re.findall(r'<article hidden data-exam="([^"]+)">(.*?)</article>', page, re.S)
        self.assertEqual(len(cases), 24)
        self.assertEqual(len({exam for exam, _ in cases}), 5)
        for exam, card in cases:
            with self.subTest(exam=exam):
                prompt, answer = card.split("<details>")
                self.assertIn("Guía de AWS", prompt)
                self.assertIn("<textarea", prompt)
                self.assertNotIn("Decisión.</strong>", prompt)
                self.assertRegex(answer, r"<strong>(Decisión\.|Elegiría )")
                self.assertRegex(answer, r"<strong>(Prueba|Ejercicio)\.")
        self.assertIn("<pre><code>", page)
        self.assertIn('href="../../hydrosim/analytics.py"', page)
        self.assertIn('href="../../docs/laboratorio.md"', page)
        self.assertNotIn("<!-- CASES -->", page)

    def test_source_cannot_inject_markup_or_unsafe_urls(self):
        source = estudio.ROOT / "docs/casos/sample.md"
        raw = (
            '<script>unexpected()</script> [external](//bad.example) '
            '[bad](javascript:bad) [outside](../../../private) '
            '[valid](https://example.org/?a=1&b=2)\n\n'
            '```sh\necho "<script>"\n```'
        )
        html = estudio.blocks(raw, source)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertEqual(html.count("href="), 1)
        self.assertIn('href="https://example.org/?a=1&amp;b=2"', html)

    def test_missing_decision_fails_instead_of_disclosing_it_as_prompt(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "sample.md"
            path.write_text("# Sample\n\n## 1. Domain\n\nPrompt only.\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "sample.md"):
                estudio.render_exam(path)
