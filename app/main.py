import argparse
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import ttk
from uuid import uuid4

from app.backend import Backend, BackendError, BackendHTTPError, StreamCancellation


PAPER = "#faf8f2"
INK = "#201f1d"
MUTED = "#645e54"
SIDEBAR = "#212724"
ACCENT = "#17604c"
WHITE = "#ffffff"
MODEL_STATUS = {
    "ready": "бэлэн",
    "missing": "загвар суулгаагүй",
    "offline": "Ollama тасарсан",
    "unavailable": "төлөв тодорхойгүй",
}


def model_summary(data):
    state = MODEL_STATUS.get(data["status"], MODEL_STATUS["unavailable"])
    return f"Backend холбогдсон · {data['model']} · {state}"


class Desktop:
    def __init__(self, root, backend):
        self.root = root
        self.backend = backend
        self.events = Queue()
        self.busy = False
        self.checking_status = False
        self.selected = None
        self.conversations = []
        self.turns = []
        self.pending = None
        self.cancellation = None
        self.unfinished = {}
        self.notice = tk.StringVar()
        self.title = tk.StringVar(value="Шинэ чат")
        self.health = tk.StringVar(value="Холболт шалгаж байна…")
        self.build()
        self.poll_job = self.root.after(35, self.poll)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh(reopen=True)

    def build(self):
        root = self.root
        root.title("JARVIS Desktop")
        root.geometry("1060x720")
        root.minsize(760, 525)
        root.configure(bg=PAPER)

        sidebar = tk.Frame(root, bg=SIDEBAR, width=245)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)
        tk.Label(sidebar, text="JARVIS", bg=SIDEBAR, fg="#f1f4eb", font=("DejaVu Sans", 23, "bold")).pack(
            anchor="w", padx=23, pady=(24, 16)
        )
        self.new_button = tk.Button(sidebar, text="+  Шинэ чат", command=self.new_chat, bg="#35423a",
                                   fg=WHITE, activebackground="#496157", activeforeground=WHITE,
                                   relief="flat", padx=12, pady=7, anchor="w")
        self.new_button.pack(fill="x", padx=17)
        tk.Label(sidebar, text="Өмнөх чатууд", bg=SIDEBAR, fg="#d1d8cf", font=("DejaVu Sans", 10)).pack(
            anchor="w", padx=22, pady=(23, 8)
        )
        self.history = tk.Listbox(sidebar, bg=SIDEBAR, fg="#f1f4eb", selectbackground="#466255",
                                  selectforeground=WHITE, font=("DejaVu Sans", 11), relief="flat",
                                  highlightthickness=0, activestyle="none", exportselection=False)
        self.history.pack(fill="both", expand=True, padx=17, pady=(0, 14))
        self.history.bind("<<ListboxSelect>>", self.open_chat)

        panel = tk.Frame(root, bg=PAPER, padx=25, pady=18)
        panel.pack(side="left", fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        tk.Label(panel, textvariable=self.title, bg=PAPER, fg=INK, anchor="w",
                 font=("DejaVu Sans", 19, "bold")).grid(row=0, column=0, sticky="ew")
        self.refresh_button = ttk.Button(panel, text="Сэргээх", command=self.refresh)
        self.refresh_button.grid(row=0, column=1, sticky="e")
        tk.Label(panel, textvariable=self.health, bg=PAPER, fg=MUTED, anchor="w",
                 font=("DejaVu Sans", 10)).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(3, 13))

        thread = tk.Frame(panel, bg=WHITE)
        thread.grid(row=2, column=0, columnspan=2, sticky="nsew")
        scroll = ttk.Scrollbar(thread)
        scroll.pack(side="right", fill="y")
        self.thread = tk.Text(thread, bg=WHITE, fg=INK, font=("DejaVu Sans", 12),
                              padx=18, pady=14, wrap="word", state="disabled", relief="flat",
                              highlightthickness=0, yscrollcommand=scroll.set)
        self.thread.pack(fill="both", expand=True)
        scroll.configure(command=self.thread.yview)
        self.thread.tag_configure("label", font=("DejaVu Sans", 10, "bold"), foreground=ACCENT)
        self.thread.tag_configure("hint", foreground=MUTED)
        self.thread.tag_configure("error", foreground="#9a3329")

        composer = tk.Frame(panel, bg=PAPER)
        composer.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        composer.columnconfigure(0, weight=1)
        tk.Label(composer, text="Мессеж", bg=PAPER, fg=INK).grid(row=0, column=0, sticky="w")
        self.entry = tk.Text(composer, bg=WHITE, fg=INK, insertbackground=INK, height=3, wrap="word",
                             font=("DejaVu Sans", 12), padx=9, pady=6, relief="flat")
        self.entry.grid(row=1, column=0, sticky="ew", pady=(3, 0))
        self.entry.bind("<Control-Return>", self.keyboard_send)
        actions = tk.Frame(composer, bg=PAPER)
        actions.grid(row=1, column=1, sticky="se", padx=(10, 0))
        self.send_button = tk.Button(actions, text="Илгээх", command=self.send, relief="flat", bg=ACCENT,
                                     fg=WHITE, activebackground="#124b3c", activeforeground=WHITE, padx=18, pady=8)
        self.send_button.pack(fill="x")
        self.retry_button = ttk.Button(actions, text="Дахин оролдох", command=self.retry)
        self.retry_button.pack(fill="x", pady=(4, 0))
        self.reuse_button = ttk.Button(actions, text="Ноорогт авах", command=self.reuse_question)
        self.reuse_button.pack(fill="x", pady=(4, 0))
        self.cancel_button = ttk.Button(actions, text="Хариулт цуцлах", command=self.cancel)
        self.cancel_button.pack(fill="x", pady=(4, 0))
        tk.Label(panel, textvariable=self.notice, bg=PAPER, fg=MUTED, anchor="w").grid(
            row=4, column=0, columnspan=2, sticky="ew", pady=(6, 0)
        )
        self.render()

    def update_controls(self):
        state = "disabled" if self.busy else "normal"
        for widget in (self.history, self.new_button, self.refresh_button, self.send_button):
            widget.configure(state=state)
        retry_state = "normal" if not self.busy and self.failed_turn() else "disabled"
        self.retry_button.configure(state=retry_state)
        self.reuse_button.configure(state=retry_state)
        self.cancel_button.configure(state="normal" if self.cancellation else "disabled")

    def failed_turn(self):
        return next((turn for turn in reversed(self.turns) if turn["reply"] is None), None)

    def render(self):
        position = self.thread.yview()
        self.thread.configure(state="normal")
        self.thread.delete("1.0", "end")
        if not self.turns:
            self.thread.insert("end", "Эндээс мессеж бичиж эхлээрэй.\n", "hint")
        failed = self.failed_turn()
        for turn in self.turns:
            self.thread.insert("end", "Та\n", "label")
            self.thread.insert("end", turn["content"] + "\n\n")
            self.thread.insert("end", "JARVIS\n", "label")
            text = turn["reply"] if turn["reply"] is not None else turn.get("partial", "")
            if text:
                self.thread.insert("end", text)
            if turn is self.pending:
                if not text:
                    self.thread.insert("end", "Хариулж байна…", "hint")
            elif turn.get("error"):
                if text:
                    self.thread.insert("end", "\n\nХариулт дутуу үлдлээ. ", "error")
                self.thread.insert("end", turn["error"], "error")
            elif turn["reply"] is None:
                hint = "Хариулт хадгалагдаагүй."
                if turn is failed:
                    hint += " Дахин оролдох товчийг ашиглана уу."
                self.thread.insert("end", hint, "hint")
            self.thread.insert("end", "\n\n")
        self.thread.configure(state="disabled")
        if self.pending or position[1] >= .98:
            self.thread.see("end")
        else:
            self.thread.yview_moveto(position[0])

    def put(self, kind, data):
        self.events.put((kind, data))

    def work(self, action, success, error):
        def run():
            try:
                self.put(success, action())
            except (BackendError, OSError, ValueError, KeyError, TypeError) as exc:
                self.put(error, str(exc))

        Thread(target=run, daemon=True).start()

    def refresh(self, *, reopen=False):
        if self.busy:
            return
        if not self.checking_status:
            self.checking_status = True
            self.health.set("Холболт шалгаж байна…")
            self.work(self.backend.status, "model", "model_error")
        selected = self.selected

        def read():
            chats = self.backend.conversations()
            ids = {chat["id"] for chat in chats}
            target = selected if selected in ids else None
            if reopen and chats:
                target = chats[0]["id"]
            return chats, target, self.backend.messages(target) if target else []

        self.busy = True
        self.update_controls()
        self.work(read, "refreshed", "load_error")

    def select_title(self):
        row = next((chat for chat in self.conversations if chat["id"] == self.selected), None)
        self.title.set(row["title"] if row else ("Чат" if self.selected else "Шинэ чат"))

    def fill_history(self, chats):
        self.conversations = chats
        self.history.configure(state="normal")
        self.history.delete(0, "end")
        for index, chat in enumerate(chats):
            self.history.insert("end", chat["title"])
            if chat["id"] == self.selected:
                self.history.selection_set(index)
        self.select_title()

    def open_chat(self, _event=None):
        indices = self.history.curselection()
        if self.busy or not indices:
            return
        target = self.conversations[indices[0]]["id"]
        if target == self.selected:
            return
        self.busy = True
        self.notice.set("")
        self.update_controls()
        self.work(lambda: (target, self.backend.messages(target)), "opened", "load_error")

    def change_chat(self, target, turns):
        self.selected = target
        local = self.unfinished.get(target, {})
        merged = []
        for turn in turns:
            request_id = turn["request_id"]
            if turn["reply"] is not None:
                local.pop(request_id, None)
            merged.append(local.get(request_id, turn))
        seen = {turn["request_id"] for turn in merged}
        self.turns = merged + [turn for request_id, turn in local.items() if request_id not in seen]
        self.select_title()
        self.render()

    def new_chat(self):
        if not self.busy:
            self.history.selection_clear(0, "end")
            self.unfinished.pop(None, None)
            self.change_chat(None, [])
            self.notice.set("")
            self.entry.delete("1.0", "end")
            self.entry.focus_set()
            self.update_controls()

    def keyboard_send(self, _event):
        self.send()
        return "break"

    def send(self):
        if self.busy:
            return
        content = self.entry.get("1.0", "end-1c").strip()
        if not content or len(content) > 4000:
            self.notice.set("1–4000 тэмдэгттэй мессеж оруулна уу.")
            return
        self.entry.delete("1.0", "end")
        turn = self.failed_turn()
        if turn is None or turn["content"] != content:
            turn = {"request_id": str(uuid4()), "content": content, "reply": None}
            self.turns.append(turn)
        self.dispatch(turn)

    def retry(self):
        if not self.busy and (turn := self.failed_turn()):
            self.dispatch(turn)

    def reuse_question(self):
        if not self.busy and (turn := self.failed_turn()):
            self.entry.delete("1.0", "end")
            self.entry.insert("1.0", turn["content"])
            self.entry.focus_set()

    def dispatch(self, turn):
        self.pending = turn
        turn.pop("partial", None)
        turn.pop("error", None)
        self.unfinished.setdefault(self.selected, {})[turn["request_id"]] = turn
        self.busy = True
        if self.selected is None:
            self.notice.set("Чат үүсгэж байна…")
            self.work(self.backend.create_conversation, "target", "send_error")
        else:
            self.start_stream()
        self.render()
        self.update_controls()

    def start_stream(self):
        cancellation = self.cancellation = StreamCancellation()
        target = self.selected
        request_id = self.pending["request_id"]
        content = self.pending["content"]
        self.notice.set("Хариулж байна…")

        def emit(kind, data):
            self.put("stream", (cancellation, kind, data))

        def run():
            try:
                for delay in (0.1, 0.25, 0.5, None):
                    try:
                        reply = self.backend.send(
                            target, request_id, content, lambda value: emit("delta", value),
                            cancellation=cancellation,
                        )
                        emit("sent", reply)
                        return
                    except BackendHTTPError as error:
                        if error.status != 409 or delay is None:
                            raise
                        cancellation.wait(delay)
            except (BackendError, OSError, ValueError, KeyError, TypeError) as error:
                emit("send_error", str(error))

        Thread(target=run, daemon=True).start()

    def finish_request(self):
        self.pending = None
        self.cancellation = None
        self.busy = False
        self.notice.set("")
        self.render()
        self.update_controls()

    def cancel(self):
        if self.cancellation is None:
            return
        self.cancellation.cancel()
        self.pending["error"] = "Хариултыг цуцалсан. Дахин оролдох боломжтой."
        self.finish_request()
        self.work(self.backend.conversations, "history", "history_error")

    def close(self):
        if self.cancellation is not None:
            self.cancellation.cancel()
        self.root.after_cancel(self.poll_job)
        self.root.destroy()

    def poll(self):
        dirty = False
        try:
            for _ in range(100):
                kind, data = self.events.get_nowait()
                if kind == "stream":
                    cancellation, kind, data = data
                    if cancellation is not self.cancellation:
                        continue
                    if kind == "delta":
                        self.pending["partial"] = self.pending.get("partial", "") + data
                        dirty = True
                        continue
                self.handle(kind, data)
        except Empty:
            pass
        if dirty:
            self.render()
        self.poll_job = self.root.after(35, self.poll)

    def handle(self, kind, data):
        match kind:
            case "model":
                self.checking_status = False
                self.health.set(model_summary(data))
            case "model_error":
                self.checking_status = False
                self.health.set(data)
            case "refreshed":
                chats, target, turns = data
                self.change_chat(target, turns)
                self.fill_history(chats)
                self.notice.set("")
                self.busy = False
            case "opened":
                self.change_chat(*data)
                self.entry.delete("1.0", "end")
                self.busy = False
            case "target":
                self.unfinished[data] = self.unfinished.pop(None)
                self.selected = data
                self.select_title()
                self.start_stream()
            case "sent":
                self.pending["reply"] = data
                self.pending.pop("partial", None)
                self.unfinished[self.selected].pop(self.pending["request_id"], None)
                self.finish_request()
                self.work(self.backend.conversations, "history", "history_error")
            case "send_error":
                self.pending["error"] = data
                self.finish_request()
                if self.selected is not None:
                    self.work(self.backend.conversations, "history", "history_error")
            case "history":
                self.fill_history(data)
            case "load_error":
                self.fill_history(self.conversations)
                self.busy = False
                self.notice.set(data)
            case "history_error" if not self.busy:
                self.notice.set(data)
        self.update_controls()


def main():
    parser = argparse.ArgumentParser(description="JARVIS Desktop")
    parser.add_argument("--backend", default="http://127.0.0.1:8000")
    parser.add_argument("--check-backend", action="store_true", help="Цонх нээлгүй backend болон загварын төлөв шалгана.")
    args = parser.parse_args()
    try:
        backend = Backend(args.backend)
        if args.check_backend:
            model = backend.status()
            print(model_summary(model))
            return 0 if model["status"] == "ready" else 1
        root = tk.Tk()
    except (ValueError, BackendError, tk.TclError) as error:
        if args.check_backend:
            parser.exit(1, f"{error}\n")
        parser.exit(2, f"Desktop цонхыг нээж чадсангүй. {error}\n")
    Desktop(root, backend)
    root.mainloop()


if __name__ == "__main__":
    raise SystemExit(main())
