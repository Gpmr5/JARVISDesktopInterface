from queue import Queue
from socket import SHUT_RDWR
import unittest
from unittest.mock import Mock

from app.backend import StreamCancellation, StreamCancelled
from app.main import Desktop


class RecoveryTests(unittest.TestCase):
    def test_cancel_interrupts_transport_and_ignores_late_events(self):
        socket = Mock()
        cancel = StreamCancellation()
        cancel.attach(socket)
        app = Desktop.__new__(Desktop)
        app.events = Queue()
        app.root = Mock()
        app.notice = Mock()
        app.render = Mock()
        app.update_controls = Mock()
        app.work = Mock()
        app.backend = Mock()
        app.busy = True
        app.cancellation = cancel
        turn = {"reply": None, "partial": "Хэсэг"}
        app.pending = turn
        app.cancel()
        socket.shutdown.assert_called_once_with(SHUT_RDWR)
        with self.assertRaises(StreamCancelled):
            cancel.check()
        self.assertFalse(app.busy)
        self.assertIsNone(app.pending)
        self.assertIsNone(app.cancellation)
        self.assertEqual(turn["partial"], "Хэсэг")

        app.cancellation = StreamCancellation()
        app.pending = {"reply": None}
        app.put("stream", (cancel, "delta", "Хоцорсон хэсэг"))
        app.put("stream", (cancel, "sent", "Хоцорсон хариулт"))
        app.poll()
        self.assertEqual(app.pending, {"reply": None})
        self.assertIn("цуцалсан", turn["error"])

    def test_history_uses_stored_reply_and_keeps_local_attempts(self):
        app = Desktop.__new__(Desktop)
        app.render = Mock()
        app.select_title = Mock()
        local = {"request_id": "one", "content": "Эхний асуулт", "reply": None,
                 "partial": "Хэсэг", "error": "Холболт тасарлаа."}
        unsent = {"request_id": "two", "content": "Дараагийн асуулт", "reply": None}
        app.unfinished = {"chat": {"one": local, "two": unsent}}
        stored = {"request_id": "one", "content": "Эхний асуулт", "reply": None}
        app.change_chat("chat", [stored])
        self.assertEqual(app.turns, [local, unsent])

        complete = {**stored, "reply": "Бүтэн хариулт."}
        app.change_chat("chat", [complete])
        self.assertEqual(app.turns, [complete, unsent])
        self.assertEqual(app.unfinished["chat"], {"two": unsent})
        self.assertIs(app.failed_turn(), unsent)

    def test_sending_unchanged_reused_question_keeps_request_id(self):
        app = Desktop.__new__(Desktop)
        app.busy = False
        turn = {"request_id": "existing", "content": "Дахин оролдох асуулт", "reply": None}
        app.turns = [turn]
        app.entry = Mock()
        app.entry.get.return_value = turn["content"]
        app.dispatch = Mock()

        app.reuse_question()
        app.entry.insert.assert_called_once_with("1.0", turn["content"])
        app.send()
        app.dispatch.assert_called_once_with(turn)
        self.assertEqual(app.turns, [turn])
