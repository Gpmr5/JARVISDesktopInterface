"""HTTP client for AIChatAssistant's conversation and SSE endpoints."""

from http.client import HTTPConnection, HTTPException
import json
from socket import SHUT_RDWR
from threading import Event, Lock
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPHandler, ProxyHandler, Request, build_opener


class BackendError(RuntimeError):
    pass


class BackendHTTPError(BackendError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class StreamCancelled(BackendError):
    pass


class StreamCancellation:
    def __init__(self):
        self.event = Event()
        self.lock = Lock()
        self.socket = None

    def attach(self, socket):
        with self.lock:
            self.check()
            self.socket = socket

    def detach(self):
        with self.lock:
            self.socket = None

    def cancel(self):
        with self.lock:
            self.event.set()
            if self.socket is not None:
                try:
                    self.socket.shutdown(SHUT_RDWR)
                except OSError:
                    pass

    def check(self):
        if self.event.is_set():
            raise StreamCancelled("Хариултыг цуцалсан.")

    def wait(self, delay):
        self.event.wait(delay)
        self.check()


class StreamHTTPHandler(HTTPHandler):
    def __init__(self, cancellation):
        super().__init__()
        self.cancellation = cancellation

    def http_open(self, request):
        cancellation = self.cancellation

        class StreamConnection(HTTPConnection):
            def connect(self):
                cancellation.check()
                super().connect()
                try:
                    cancellation.attach(self.sock)
                except StreamCancelled:
                    self.close()
                    raise

        return self.do_open(StreamConnection, request)


def read_events(stream):
    fields = []
    for line in stream:
        line = line.decode("utf-8").rstrip("\r\n")
        if line.startswith("data:"):
            fields.append(line[5:].removeprefix(" "))
        elif not line and fields:
            event = json.loads("\n".join(fields))
            if not isinstance(event, dict):
                raise BackendError("Чатын хариултын бүтэц буруу байна.")
            yield event
            fields.clear()


class Backend:
    def __init__(self, url: str):
        parts = urlsplit(url)
        if (
            parts.scheme != "http" or parts.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parts.username is not None or parts.password is not None
            or parts.path not in {"", "/"} or parts.query or parts.fragment
        ):
            raise ValueError("AIChatAssistant-ийн локал HTTP хаягийг оруулна уу.")
        self.url = url.rstrip("/")
        self.opener = build_opener(ProxyHandler({}))

    def open(self, path, *, method="GET", payload=None, timeout=5, cancellation=None):
        body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        request = Request(self.url + "/api" + path, data=body, method=method, headers=headers)
        opener = self.opener
        if cancellation is not None:
            cancellation.check()
            opener = build_opener(ProxyHandler({}), StreamHTTPHandler(cancellation))
        try:
            return opener.open(request, timeout=timeout)
        except HTTPError as error:
            message = ""
            with error:
                try:
                    detail = json.load(error).get("detail")
                    message = detail if isinstance(detail, str) else ""
                except (ValueError, AttributeError, OSError):
                    pass
            raise BackendHTTPError(error.code, message or f"AIChatAssistant алдаа буцаалаа ({error.code}).") from None
        except (URLError, OSError) as error:
            cause = error.reason if isinstance(error, URLError) else error
            if isinstance(cause, TimeoutError):
                raise BackendError(f"AIChatAssistant хугацаандаа хариулсангүй ({self.url}).") from None
            raise BackendError(
                f"AIChatAssistant-тай холбогдож чадсангүй ({self.url}). Серверээ асаагаад дахин оролдоно уу."
            ) from None

    def json(self, path, **options):
        with self.open(path, **options) as response:
            try:
                return json.load(response)
            except (ValueError, UnicodeError, OSError):
                raise BackendError("AIChatAssistant-ийн хариуг уншиж чадсангүй.") from None

    def status(self):
        data = self.json("/chat/model", timeout=12)
        if not isinstance(data, dict) or not {"model", "status"} <= data.keys():
            raise BackendError("AIChatAssistant-ийн загварын төлөв олдсонгүй.")
        return data

    def conversations(self):
        return self.json("/conversations")

    def messages(self, conversation):
        return self.json(f"/conversations/{conversation}/messages")

    def create_conversation(self):
        return self.json("/conversations", method="POST")["id"]

    def send(self, conversation, request_id, content, on_delta, *, cancellation=None):
        try:
            return self._send(conversation, request_id, content, on_delta, cancellation)
        except BackendError:
            if cancellation is not None:
                cancellation.check()
            raise
        finally:
            if cancellation is not None:
                cancellation.detach()

    def _send(self, conversation, request_id, content, on_delta, cancellation):
        payload = {"request_id": request_id, "content": content}
        with self.open(f"/conversations/{conversation}/messages", method="POST", payload=payload,
                       timeout=250, cancellation=cancellation) as response:
            if response.headers.get_content_type() != "text/event-stream":
                raise BackendError("Чатын хариултын урсгал олдсонгүй.")
            try:
                for event in read_events(response):
                    if cancellation is not None:
                        cancellation.check()
                    match event.get("type"):
                        case "delta" if isinstance(event.get("text"), str):
                            on_delta(event["text"])
                        case "done" if isinstance(event.get("reply"), str):
                            return event["reply"]
                        case "error":
                            message = event.get("message")
                            raise BackendError(
                                message if isinstance(message, str) and message.strip()
                                else "AIChatAssistant мессежид хариулж чадсангүй."
                            )
            except TimeoutError:
                raise BackendError("Хариултын урсгалын хүлээлгийн хугацаа дууслаа.") from None
            except (OSError, HTTPException):
                raise BackendError("Хариулт ирж байх үед холболт тасарлаа.") from None
            except ValueError:
                raise BackendError("Чатын хариултын урсгалын бүтэц буруу байна.") from None
        raise BackendError("AIChatAssistant хариулт дуусахаас өмнө урсгалыг хаалаа.")
