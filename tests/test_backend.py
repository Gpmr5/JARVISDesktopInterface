from email.message import Message
from io import BytesIO
import unittest
from unittest.mock import patch

from app.backend import Backend, BackendError, read_events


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


    def test_stream_returns_final_reply_and_forwards_deltas(self):
        reply = 'Сайн уу!'
        wire = (
            'data: {"type":"delta","text":"Сайн уу"}\n\n'
            'data: {"type":"done","reply":"Сайн уу!"}\n\n'
        )
        fragments = []
        backend = Backend("http://localhost:8000")
        with patch.object(backend, "open", return_value=self.stream(wire)):
            self.assertEqual(backend.send("chat", "request", "сайн уу", fragments.append), reply)
        self.assertEqual(fragments, ["Сайн уу"])

    def test_failed_stream_distinguishes_backend_error_and_unfinished_response(self):
        backend = Backend("http://localhost:8000")
        cases = [
            ('data: {"type":"error","message":"Ollama загвар олдсонгүй."}\n\n', "Ollama загвар олдсонгүй"),
            ('data: {"type":"delta","text":"Эхлэл"}\n\n', "хариулт дуусахаас өмнө"),
        ]
        for wire, message in cases:
            with self.subTest(message=message):
                with patch.object(backend, "open", return_value=self.stream(wire)):
                    with self.assertRaisesRegex(BackendError, message):
                        backend.send("chat", "request", "сайн уу", lambda _: None)

    @staticmethod
    def stream(wire):
        response = BytesIO(wire.encode())
        response.headers = Message()
        response.headers["Content-Type"] = "text/event-stream"
        return response
