"""HTTP client for AIChatAssistant's conversation and SSE endpoints."""

from http.client import HTTPException
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener


class BackendError(RuntimeError):
    pass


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

    def open(self, path, *, method="GET", payload=None, timeout=5):
        body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        request = Request(self.url + "/api" + path, data=body, method=method, headers=headers)
        try:
            return self.opener.open(request, timeout=timeout)
        except HTTPError as error:
            message = ""
            with error:
                try:
                    detail = json.load(error).get("detail")
                    message = detail if isinstance(detail, str) else ""
                except (ValueError, AttributeError, OSError):
                    pass
            raise BackendError(message or f"AIChatAssistant алдаа буцаалаа ({error.code}).") from None
        except (URLError, OSError):
            raise BackendError("AIChatAssistant-тай холбогдож чадсангүй.") from None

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

    def send(self, conversation, request_id, content, on_delta):
        payload = {"request_id": request_id, "content": content}
        with self.open(f"/conversations/{conversation}/messages", method="POST", payload=payload, timeout=250) as response:
            if response.headers.get_content_type() != "text/event-stream":
                raise BackendError("Чатын хариултын урсгал олдсонгүй.")
            try:
                for event in read_events(response):
                    match event.get("type"):
                        case "delta" if isinstance(event.get("text"), str):
                            on_delta(event["text"])
                        case "done" if isinstance(event.get("reply"), str):
                            return event["reply"]
                        case "error":
                            raise BackendError(event.get("message", "Хариулж чадсангүй."))
            except (ValueError, UnicodeError, OSError, HTTPException):
                raise BackendError("Чатын хариултыг уншиж чадсангүй.") from None
        raise BackendError("Хариултын урсгал тасарлаа.")
