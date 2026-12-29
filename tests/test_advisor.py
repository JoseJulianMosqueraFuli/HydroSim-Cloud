from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest.mock import patch

from hydrosim.advisor import advise, search


def _response(citations):
    draft = {"answer": "Revisa la alternativa de red.", "citations": citations}
    return {"stopReason": "end_turn", "output": {"message": {"content": [{"text": json.dumps(draft)}]}}}


class AdvisorTests(unittest.TestCase):
    def test_top_hit_reference_queries(self):
        cases = [
            ("¿Qué elegir entre VPN y Direct Connect?", "SAP-C03", 1),
            ("¿Cómo reducir costos de Airflow?", "SAP-C03", 3),
            ("¿Cuándo usar Kafka?", "DEA-C01", 1),
            ("Lake Formation", "DEA-C01", 4),
            ("Lambda CodeDeploy canary", "DOP-C02", 1),
            ("¿Cómo recuperar una tabla de DynamoDB?", "DOP-C02", 3),
            ("RAG", "AIP-C01", 1),
            ("Bedrock Guardrails", "AIP-C01", 3),
            ("MAE y persistencia", "MLA-C02", 2),
            ("SageMaker Batch Transform", "MLA-C02", 3),
        ]
        for query, exam, domain in cases:
            with self.subTest(query=query):
                hit, = search(query, limit=1)
                self.assertEqual(hit["exam"], exam)
                self.assertTrue(hit["heading"].startswith(f"{domain}. "))
                self.assertLessEqual(len(hit["excerpt"]), 800)
                source = Path(__file__).resolve().parents[1] / hit["source"]
                line = source.read_text(encoding="utf-8").splitlines()[hit["line"] - 1]
                self.assertTrue(line.startswith("**"))

    def test_filter_ranking_and_accent_normalization(self):
        hits = search("CIFRADO y recuperación")
        self.assertEqual(hits, search("cifrado y recuperacion"))
        self.assertGreater(len(hits), 1)
        self.assertEqual(hits, sorted(hits, key=lambda item: -item["score"]))
        self.assertEqual(len(hits), len({(h["exam"], h["heading"]) for h in hits}))
        self.assertEqual(search("VPN", exam="aip-c01"), [])
        self.assertEqual(search("Glue", exam="dea-c01")[0]["exam"], "DEA-C01")

    def test_invalid_requests(self):
        for query, options in [
            ("", {}), ("x" * 301, {}), ("hola\nmundo", {}),
            ("Glue", {"exam": "../private"}), ("Glue", {"limit": True}),
            ("Glue", {"limit": 6}), ("Glue", {"limit": 0}),
        ]:
            with self.subTest(query=query), self.assertRaises(ValueError):
                search(query, **options)

    @patch("hydrosim.advisor._converse")
    def test_local_by_default_and_abstains_without_evidence(self, call):
        self.assertTrue(advise("VPN")["hits"])
        for question in ("¿Cuál es la capital de Colombia?", "¿Cómo cambiar un neumático?", "AWS"):
            with self.subTest(question=question):
                self.assertFalse(advise(question, model_id="demo")["hits"])
        call.assert_not_called()

    @patch("hydrosim.advisor._converse")
    def test_only_indexed_terms_sent_and_literal_citation_resolves(self, call):
        question = "VPN Direct Connect privadísimo"
        hit = search(question)[0]
        quote = hit["excerpt"][:30]
        call.return_value = _response([{"id": 1, "quote": quote}])
        answer = advise(question, model_id="demo")
        self.assertEqual(answer["citations"], [
            {"source": hit["source"], "line": hit["line"], "quote": quote}
        ])
        self.assertTrue(answer["requires_review"])
        context = call.call_args.args[2]
        self.assertEqual(context["temas"], ["connect", "direct", "vpn"])
        self.assertNotIn("privad", str(context["temas"]))

    @patch("hydrosim.advisor._converse")
    def test_no_unsupported_quotes_or_truncated_responses(self, call):
        for response in [
            _response([]), _response([{"id": 1, "quote": "Una referencia inventada."}]),
            _response([{"id": 42, "quote": "Una referencia inventada."}]),
            {"stopReason": "max_tokens"},
        ]:
            call.return_value = response
            with self.subTest(response=response), self.assertRaisesRegex(ValueError, "citas"):
                advise("VPN", model_id="demo")
