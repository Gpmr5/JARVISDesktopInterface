"""Measure Mongolian replies through the same streaming client as Desktop."""

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import socket
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
from uuid import uuid4

from app.backend import Backend, BackendError


ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "benchmarks/mn_chat.json"
PROFILES = ("qwen3:4b,auto", "qwen3:0.6b,json")
PHASES = ("cold", "warm")
MONGOLIAN = re.compile(
    r"[өү]|(?<!\w)(?:сайн|байдаг|байна|юм|гэдэг|хөлддөг|математик|тал|дараа|"
    r"гарна|удаа|цаг|минут|гарагт|ангараг|нохой|нохойг|нэр|хүнсний|тэгээд|"
    r"номын)(?!\w)"
)
CYRILLIC = re.compile(r"[а-яёөү]")


def read_cases(path):
    cases = json.loads(path.read_text(encoding="utf-8"))
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Жишээний ID давхардахгүй, багц хоосон биш байна.")
    for case in cases:
        for pattern in case["required"]:
            re.compile(pattern)
    return cases


def score(case, reply):
    normalized = " ".join(reply.casefold().split())
    letters = sum(character.isalpha() for character in normalized)
    mongolian = bool(letters and len(CYRILLIC.findall(normalized)) / letters >= 0.7
                     and MONGOLIAN.search(normalized))
    missing = [pattern for pattern in case["required"] if not re.search(pattern, normalized)]
    return {"mongolian": mongolian, "relevant": not missing, "missing": missing}


class Ollama(Backend):
    """Use only loopback Ollama, reusing the client's direct HTTP handling."""

    def installed(self):
        return {
            item["name"]: item.get("digest")
            for item in self.json("/tags")["models"]
        }

    def resident(self, model):
        return any(item["name"] == model for item in self.json("/ps")["models"])

    def set_residency(self, model, warm):
        if self.resident(model) != warm:
            self.json("/generate", method="POST", timeout=120, payload={
                "model": model, "keep_alive": "5m" if warm else 0, "stream": False,
            })
        for _ in range(20):
            if self.resident(model) == warm:
                return
            sleep(0.1)
        raise ValueError(f"{model} загварын санах ойн төлөвийг баталгаажуулж чадсангүй.")


@contextmanager
def isolated_backend(args, model, mode, workspace):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    source = args.assistant.resolve()
    python = source / ".venv/bin/python"
    if not python.is_file():
        raise ValueError(f"AIChatAssistant-ийн Python олдсонгүй ({python}).")
    env = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": str(source),
        "DATABASE_URL": "sqlite:///./benchmark.db",
        "OLLAMA_BASE_URL": args.ollama,
        "OLLAMA_MODEL": model,
        "OLLAMA_REPLY_MODE": mode,
        "OLLAMA_MAX_OUTPUT_TOKENS": str(args.max_tokens),
        "OLLAMA_TIMEOUT_SECONDS": str(args.timeout),
        "ENABLE_DOCUMENTS": "false",
        "ENABLE_OFFICIAL_SOURCES": "false",
    }
    for key in ("MEMORY_BASE_URL", "TOOL_BASE_URL", "SPEECH_BASE_URL", "VOICE_BASE_URL"):
        env.pop(key, None)
    backend = Backend(f"http://127.0.0.1:{port}")
    with TemporaryDirectory(dir=workspace) as directory:
        with subprocess.Popen(
            [str(python), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
             "--port", str(port), "--log-level", "error", "--no-access-log"],
            cwd=directory, env=env,
        ) as process:
            try:
                for _ in range(60):
                    if process.poll() is not None:
                        break
                    try:
                        status = backend.status()
                    except BackendError:
                        sleep(0.2)
                        continue
                    if status["model"] == model and status["status"] == "ready":
                        yield backend
                        return
                    raise ValueError(f"AIChatAssistant дээр {model} бэлэн биш байна.")
                raise ValueError("Туршилтын AIChatAssistant ассангүй.")
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()


def measure(backend, ollama, model, case, phase):
    result = {
        "id": case["id"], "phase": phase,
        "route": "backend" if case["category"] == "Мэндчилгээ" else "model",
        "first_text_s": None, "total_s": None, "reply": None, "error": None,
    }
    try:
        conversation = backend.create_conversation()
        if case.get("context"):
            seed = backend.send(conversation, str(uuid4()), case["context"], lambda _: None)
            if not seed.strip():
                raise BackendError("Өмнөх мессежид хариу ирсэнгүй.")
        if result["route"] == "model":
            ollama.set_residency(model, warm=phase == "warm")
    except (BackendError, ValueError) as error:
        return {**result, "error": f"Бэлтгэл · {error}"}

    started = perf_counter()
    fragments = []

    def on_delta(text):
        fragments.append(text)
        if result["first_text_s"] is None and text.strip():
            result["first_text_s"] = perf_counter() - started

    try:
        reply = backend.send(conversation, str(uuid4()), case["prompt"], on_delta)
        if not reply.strip():
            raise BackendError("Хоосон хариулт.")
        elapsed = perf_counter() - started
        if result["first_text_s"] is None:
            result["first_text_s"] = elapsed
        result["reply"] = reply
        result.update(score(case, reply))
    except BackendError as error:
        elapsed = perf_counter() - started
        result["partial"] = "".join(fragments)
        result["error"] = str(error)
    return {**result, "total_s": elapsed}


def passes(row):
    return bool(row["reply"] and row["mongolian"] and row["relevant"])


def summary(rows, expected):
    complete = [row for row in rows if row["reply"]]
    model_replies = [row for row in complete if row["route"] == "model"]
    return {
        "expected": expected,
        "recorded": len(rows),
        "complete": len(complete),
        "mongolian": sum(row["mongolian"] for row in complete),
        "relevant": sum(row["relevant"] for row in complete),
        "passes": sum(passes(row) for row in complete),
        "timed_models": len(model_replies),
        "first_s": median(row["first_text_s"] for row in model_replies) if model_replies else None,
        "total_s": median(row["total_s"] for row in model_replies) if model_replies else None,
    }


def recommend(report):
    eligible = []
    for profile in report["profiles"]:
        rows = [row for row in profile["results"] if row["route"] == "model"]
        if not profile["finished"]:
            continue
        warm = summary([row for row in rows if row["phase"] == "warm"], 0)
        eligible.append((profile, sum(passes(row) for row in rows),
                         sum(bool(row["reply"]) for row in rows), warm["first_s"]))
    if len({item[0]["model"] for item in eligible}) < 2 or not any(item[2] for item in eligible):
        return None
    return max(eligible, key=lambda item: (item[1], item[2], -(item[3] if item[3] is not None else math.inf)))[0]


def write_report(output, report):
    temporary = output / "results.tmp"
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(output / "results.json")

    lines = [
        "# Монгол чатны чанар ба хурд",
        "",
        f"Багц · {len(report['cases'])} жишээ, загвар бүрд хоёр горим. "
        f"Ollama {report['ollama_version']}, {report['max_tokens']} токен, "
        f"{report['timeout']} секундын Ollama хүлээлт.",
        "",
        "Хүйтэн горимд зорьсон загвар Ollama-ийн санах ойд байхгүй, давтан горимд ачаалагдсан "
        "гэдгийг хэмжихийн өмнө шалгасан. Контексттэй жишээнд эхний мессежийг тусдаа илгээсэн. "
        "Файлын системийн кэш хэвийн ашиглагдсан.",
        "",
        "Хэл ба нийцлийг Кирилл бичвэр, Монгол үгийн шинж, жишээ бүрийн илэрхийллээр "
        "автоматаар шалгасан. Хариултгүй мөр хувь тооцох сууринд орно. Медианд зөвхөн "
        "дууссан загварын хариултуудыг оруулсан. Мэндчилгээг API шууд хариулдаг. "
        "Автомат шалгуурын дүнг хэлний ерөнхий чадварын баталгаа гэж үзэхгүй.",
        "",
        "| Загвар / горим | Хэмжсэн | Бүрэн | Монгол | Нийцсэн | Гурвуул | Загварын хугацаа n | Эхний текст p50, с | Нийт p50, с |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    expected = len(report["cases"])
    if expected:
        for profile in report["profiles"]:
            for phase in PHASES:
                rows = [row for row in profile["results"] if row["phase"] == phase]
                stats = summary(rows, expected)
                counts = [f"{stats[key] / expected:.0%}" for key in ("complete", "mongolian", "relevant", "passes")]
                times = [f"{stats[key]:.3f}" if stats[key] is not None else "—" for key in ("first_s", "total_s")]
                label = "хүйтэн" if phase == "cold" else "давтан"
                columns = [f"{profile['model']} ({profile['mode']}) / {label}",
                           f"{stats['recorded']}/{expected}", *counts, str(stats["timed_models"]), *times]
                lines.append("| " + " | ".join(columns) + " |")
    lines.extend(["", "## Загварын сонголт", ""])
    chosen = recommend(report)
    if chosen:
        lines.append(
            f"Загварын бүрэн, Монгол хэлтэй, нийцсэн хариултын тоо, дараа нь бүрэн ирсэн "
            f"тоог харьцуулав. Тэнцвэл давтан үеийн эхний текстийн медианаар шийдэв. "
            f"Сонголт · `OLLAMA_MODEL={chosen['model']}`, "
            f"`OLLAMA_REPLY_MODE={chosen['mode']}`, "
            f"`OLLAMA_MAX_OUTPUT_TOKENS={report['max_tokens']}`."
        )
    else:
        lines.append("Загваруудын харьцуулалт бүрэн болсны дараа сонголт гарна.")
    lines.extend(["", "Жишээ бүрийн хариу, хугацаа, алдаа ба үнэлгээг [results.json](results.json)-оос харна.", ""])
    (output / "REPORT.md").write_text("\n".join(lines), encoding="utf-8")


def parse_profile(value):
    model, _, mode = value.partition(",")
    if not model or ":" not in model or mode not in {"auto", "json", "text"}:
        raise argparse.ArgumentTypeError("Загвар:tag,auto|json|text хэлбэрээр оруулна уу.")
    return model, mode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assistant", type=Path, default=ROOT.parent / "AIChatAssistant")
    parser.add_argument("--ollama", default="http://127.0.0.1:11434")
    parser.add_argument("--cases", type=Path, default=CASES)
    parser.add_argument("--profile", action="append", type=parse_profile)
    parser.add_argument("--max-tokens", type=int, choices=range(32, 2049), metavar="32–2048", default=320)
    parser.add_argument("--timeout", type=int, choices=range(1, 121), metavar="1–120", default=120)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--append", action="store_true", help="Өмнөх тайланд шинэ загварын хэмжилт нэмнэ.")
    args = parser.parse_args()
    try:
        ollama = Ollama(args.ollama)
        args.ollama = ollama.url
        profiles = args.profile or [parse_profile(profile) for profile in PROFILES]
        if len(set(profiles)) != len(profiles):
            raise ValueError("Ижил загвар ба горим давхардахгүй.")
        cases = read_cases(args.cases)
        try:
            installed = ollama.installed()
        except BackendError as error:
            raise ValueError(f"Ollama-ийн загварын жагсаалт олдсонгүй ({ollama.url}).") from error
        missing = [model for model, _ in profiles if model not in installed]
        if missing:
            raise ValueError(f"Ollama загвар олдсонгүй · {', '.join(missing)}")
        output = args.output.resolve()
        version = ollama.json("/version")["version"]
        settings = {
            "ollama_version": version, "max_tokens": args.max_tokens,
            "timeout": args.timeout, "cases": cases,
        }
        if args.append:
            report = json.loads((output / "results.json").read_text(encoding="utf-8"))
            if any(report.get(key) != value for key, value in settings.items()):
                raise ValueError("Өмнөх тайлангийн багц, Ollama хувилбар эсвэл хэмжилтийн тохиргоо зөрж байна.")
            previous = {(item["model"], item["mode"]) for item in report["profiles"]}
            if previous.intersection(profiles):
                raise ValueError("Загварын энэ тохиргоо өмнөх тайланд бүртгэгдсэн байна.")
        else:
            output.mkdir(parents=True, exist_ok=False)
            report = {**settings, "profiles": []}
        for model, mode in profiles:
            profile = {
                "model": model, "digest": installed[model], "mode": mode,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "finished": False, "results": [],
            }
            report["profiles"].append(profile)
            write_report(output, report)
            with isolated_backend(args, model, mode, output) as backend:
                for case in cases:
                    for phase in PHASES:
                        row = measure(backend, ollama, model, case, phase)
                        profile["results"].append(row)
                        write_report(output, report)
                        status = "OK" if passes(row) else row["error"] or "шалгуур дутуу"
                        print(f"{model} {mode} {case['id']} {phase} · {status}", flush=True)
            profile["finished"] = True
            write_report(output, report)
    except (ValueError, BackendError, OSError, KeyError) as error:
        parser.exit(1, f"{error}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
