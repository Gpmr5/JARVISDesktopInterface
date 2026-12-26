from io import BytesIO
import unittest

from app.backend import Backend, read_events


class BackendTests(unittest.TestCase):
    def test_mongolian_sse_and_multiple_fields(self):
        wire = 'data: {"type":"delta",\r\ndata: "text":"Сайн уу"}\r\n\r\n: keepalive\n\ndata: {"type":"done","reply":"Сайн уу"}\n\n'
        self.assertEqual(list(read_events(BytesIO(wire.encode()))), [
            {"type": "delta", "text": "Сайн уу"},
            {"type": "done", "reply": "Сайн уу"},
        ])

    def test_local_origin_required(self):
        self.assertEqual(Backend("http://localhost:8000/").url, "http://localhost:8000")
        with self.assertRaises(ValueError):
            Backend("http://example.com")
