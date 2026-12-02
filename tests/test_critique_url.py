"""URL critique: masking, mobile metrics, and HTTP safety. No browser is launched."""

from __future__ import annotations

import contextlib
import io
import json
import socket
import sys
import unittest
import urllib.error
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import critique_url  # noqa: E402


CATALOG = (ROOT / "taste" / "principles.yaml").read_text(encoding="utf-8") + (
    ROOT / "taste" / "anti-patterns.yaml"
).read_text(encoding="utf-8")


class CritiqueUrlTests(unittest.TestCase):
    def test_unmask_matches_bytewise_xor(self) -> None:
        payload = b"hello world!!"
        mask = b"\x01\x02\x03\x04"
        masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        self.assertEqual(critique_url._unmask_payload(masked, mask), payload)

    def test_mobile_findings_cover_contrast_and_do_not_invent_body_size(self) -> None:
        findings = critique_url.dom_metrics_to_findings(
            "https://example.com/",
            {
                "h1Count": 1,
                "bodyFontSize": None,
                "targetWidth": 1280,
                "innerWidth": 1280,
                "scrollWidth": 1280,
            },
            {
                "h1Count": 1,
                "bodyFontSize": None,
                "targetWidth": 375,
                "innerWidth": 375,
                "scrollWidth": 375,
                "contrastFailures": [
                    {"ratio": 2.1, "threshold": 4.5, "element": "p", "text": "muted"}
                ],
            },
            set(),
        )
        contrast = [item for item in findings if item.rule == "color.contrast"]
        self.assertTrue(contrast)
        self.assertTrue(any(item.message.startswith("mobile:") for item in contrast))
        self.assertFalse(any(item.rule == "a11y.size" for item in findings))
        absent = critique_url.dom_metrics_to_findings(
            "https://example.com/",
            {},
            {"h1Count": 1},
            set(),
        )
        self.assertFalse(any(item.rule == "a11y.size" for item in absent))

    def test_reported_rule_ids_exist_in_the_catalog(self) -> None:
        findings = critique_url.dom_metrics_to_findings(
            "https://example.com/",
            {
                "h1Count": 2,
                "overflowX": True,
                "targetWidth": 1280,
                "innerWidth": 1280,
                "scrollWidth": 1400,
                "fonts": ["Inter", "Newsreader", "IBM Plex Sans"],
                "bodyFontSize": 12,
                "radii": ["2px", "4px", "8px", "16px"],
                "inFlowShadows": ["card"],
                "contrastFailures": [{"ratio": 2, "threshold": 4.5, "element": "p", "text": "x"}],
                "smallTargets": [{"element": "a", "text": "go", "size": "10x10"}],
                "unlabeledControls": [{"element": "input", "name": "email"}],
                "firstFoldButtons": ["Buy", "Learn"],
                "hairlineBodyText": [{"element": "p.lead", "text": "thin", "size": 16.0, "weight": 200}],
                "nonTabularTables": [{"element": "table.metrics", "sample": "123"}],
                "unsizedImages": [{"element": "img", "src": "/hero.png"}],
            },
            {},
            set(),
        )
        self.assertTrue(findings)
        valid_dims = {"hierarchy", "spacing", "uniqueness", "restraint", "accessibility", "product_fit"}
        for item in findings:
            self.assertIn(item.rule, CATALOG)
            self.assertIn(item.dimension, valid_dims)
            self.assertNotEqual(item.dimension, "typography")
        by_rule = {item.rule: item.dimension for item in findings}
        self.assertEqual(by_rule["type.no-hairline-body"], "accessibility")
        self.assertEqual(by_rule["type.numbers"], "hierarchy")

    def test_assert_http_url_rejects_non_http_and_path_escape(self) -> None:
        for url in ("file:///etc/passwd", "javascript:alert(1)", "http://example.com//secret", "http://example.com/a\\b"):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    critique_url.assert_http_url(url)

    def test_http_fallback_reports_url_errors(self) -> None:
        with mock.patch("critique_url.urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            meta, findings = critique_url.inspect_http_fallback("https://example.com/", set())
        self.assertIn("error", meta)
        self.assertEqual(findings, [])

        def fail_document(*_args, **_kwargs):
            raise urllib.error.HTTPError("https://example.com/", 500, "nope", hdrs=None, fp=None)

        with mock.patch("critique_url.urllib.request.urlopen", side_effect=fail_document):
            meta, findings = critique_url.inspect_http_fallback("https://example.com/page", set())
        self.assertIn("error", meta)
        self.assertEqual(findings, [])

    def test_unreachable_localhost_port_exits_nonzero_and_fails(self) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            unused_port = probe.getsockname()[1]
        url = f"http://127.0.0.1:{unused_port}/"

        stdout_json = io.StringIO()
        stderr_json = io.StringIO()
        with contextlib.redirect_stdout(stdout_json), contextlib.redirect_stderr(stderr_json):
            rc_json = critique_url.main([url, "--no-browser", "--format", "json"])
        self.assertNotEqual(rc_json, 0)
        payload = json.loads(stdout_json.getvalue())
        self.assertFalse(payload["passed"])
        self.assertTrue(payload["meta"].get("error"))

        stdout_text = io.StringIO()
        stderr_text = io.StringIO()
        with contextlib.redirect_stdout(stdout_text), contextlib.redirect_stderr(stderr_text):
            rc_text = critique_url.main([url, "--no-browser", "--warn-only"])
        self.assertNotEqual(rc_text, 0)
        self.assertNotIn("PASS", stdout_text.getvalue())
        self.assertIn("ERROR:", stderr_text.getvalue())

    def test_browser_error_returns_passed_false_and_exits_nonzero(self) -> None:
        with mock.patch("critique_url.find_chromium_binary", return_value="/usr/bin/chromium"), \
             mock.patch("critique_url.inspect_with_chromium", side_effect=RuntimeError("Page.navigate failed: net::ERR_CONNECTION_REFUSED")):
            result = critique_url.run_url_critique("http://127.0.0.1:9999/")
        self.assertFalse(result["passed"])
        self.assertIn("ERR_CONNECTION_REFUSED", result["meta"]["error"])

    def test_stylesheet_links_match_regardless_of_attribute_order(self) -> None:
        html = (
            '<!doctype html><html><head>'
            '<link href="/first.css" rel="stylesheet">'
            "<link rel='stylesheet' href='/second.css'>"
            '<link rel="preload stylesheet" href="/third.css">'
            '</head><body><h1>Hello</h1></body></html>'
        )
        hrefs = critique_url._extract_stylesheet_hrefs(html)
        self.assertEqual(hrefs, ["/first.css", "/second.css", "/third.css"])

        responses = {
            "http://example.test/": html.encode("utf-8"),
            "http://example.test/first.css": b'body { font-family: "Inter", sans-serif; }\n',
            "http://example.test/second.css": b".card { border-radius: 20px; box-shadow: 0 10px 20px #000; }\n",
            "http://example.test/third.css": b"a { color: #111; }\n",
        }

        class _FakeResp:
            def __init__(self, body: bytes) -> None:
                self._body = body

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, limit: int = -1) -> bytes:
                return self._body[:limit] if limit >= 0 else self._body

        with mock.patch("critique_url.urllib.request.urlopen", side_effect=lambda u, timeout=10: _FakeResp(responses[u])):
            meta, findings = critique_url.inspect_http_fallback("http://example.test/", set())
        self.assertNotIn("error", meta)
        rules = {item.rule for item in findings}
        self.assertIn("type.avoid-tells", rules)
        self.assertIn("material.gray-card-shadow", rules)

    def test_navigate_and_wait_handles_load_event_before_response_and_error_text(self) -> None:
        client = object.__new__(critique_url.CdpClient)
        client._next_id = 1
        sent: list[bytes] = []
        client._send_frame = lambda _op, payload: sent.append(payload)

        # Event arrives BEFORE Page.navigate reply — must not race/hang
        messages = iter([
            json.dumps({"method": "Page.loadEventFired", "params": {"timestamp": 1}}),
            json.dumps({"id": 1, "result": {"frameId": "F1"}}),
        ])
        client._recv_message = lambda: next(messages)
        critique_url.navigate_and_wait(client, "http://127.0.0.1:8000/")
        self.assertEqual(len(sent), 1)

        # Navigation errorText arrives without loadEventFired — must raise immediately
        err_messages = iter([
            json.dumps({"id": 2, "result": {"frameId": "F1", "errorText": "net::ERR_CONNECTION_REFUSED"}}),
        ])
        client._recv_message = lambda: next(err_messages)
        with self.assertRaises(RuntimeError):
            critique_url.navigate_and_wait(client, "http://127.0.0.1:8000/")

    def test_cdp_client_wraps_wss_with_tls(self) -> None:
        raw_sock = mock.MagicMock()
        tls_sock = mock.MagicMock()
        tls_sock.recv.side_effect = [b"HTTP/1.1 101 Switching Protocols\r\n\r\n"]
        fake_ctx = mock.MagicMock()
        fake_ctx.wrap_socket.return_value = tls_sock

        with mock.patch("critique_url.socket.create_connection", return_value=raw_sock) as conn_mock, \
             mock.patch("critique_url.ssl.create_default_context", return_value=fake_ctx):
            client = critique_url.CdpClient("wss://devtools.example.com/devtools/page/1")
        conn_mock.assert_called_once_with(("devtools.example.com", 443), timeout=15.0)
        fake_ctx.wrap_socket.assert_called_once_with(raw_sock, server_hostname="devtools.example.com")
        self.assertIs(client.sock, tls_sock)

    def test_eval_dom_js_uses_class_bits_instead_of_raw_classname(self) -> None:
        self.assertNotIn("el.className", critique_url.EVAL_DOM_JS)
        self.assertIn("classBits(el)", critique_url.EVAL_DOM_JS)


if __name__ == "__main__":
    unittest.main()
