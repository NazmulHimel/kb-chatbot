"""Measure how good the bot's answers are: 60 fixed questions, graded, saved and compared.

It asks the real pipeline with the models and settings of .env, but over documents, shop data
and a date of its own (tests/eval/). It never touches data/, except for the downloaded models.

Needs (from backend/):
    .\\tasks.ps1 install          # the development dependencies
    .\\tasks.ps1 install-ml       # embedding model (bge-m3)

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\eval.py run baseline
    .\\.venv\\Scripts\\python.exe scripts\\eval.py report baseline
    .\\.venv\\Scripts\\python.exe scripts\\eval.py compare baseline more-passages

Every answer is saved at once. If the run stops (Groq's free tier has a daily limit, or you
press Ctrl+C), the same command continues it. To try a setting, set it for one run under
another name, in PowerShell: $env:KBBOT_RAG__RERANK_TOP_N = "8"
The judge itself is checked with: .\\.venv\\Scripts\\python.exe -m pytest -m eval
"""

from __future__ import annotations

import argparse
import asyncio
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))  # the questions and their code are in tests/eval

from tests.eval.dataset import EvalQuestion, load_questions  # noqa: E402
from tests.eval.judge import JUDGE_MODEL  # noqa: E402
from tests.eval.pacing import MAX_WAIT_S, PacedLLM, PacedTransport  # noqa: E402
from tests.eval.results import RESULTS_DIR, Run, compare, differences, report  # noqa: E402
from tests.eval.runner import (  # noqa: E402
    Evaluation,
    OutageError,
    Progress,
    judge_config,
    run_config,
    run_questions,
)
from tests.eval.world import open_world  # noqa: E402

from kbbot.core.config import Settings, get_settings  # noqa: E402
from kbbot.core.logging import configure_logging  # noqa: E402
from kbbot.domain.models import utcnow  # noqa: E402

STOPPED = 2  # exit code: continue later


def _name(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,60}", value):
        raise argparse.ArgumentTypeError("letters, digits, '.', '-' and '_' only")
    return value


def _positive(value: str) -> int:
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be > 0")
    return number


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--results", type=Path, default=RESULTS_DIR, help="folder of the results")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="start a run, or continue it")
    run.add_argument("name", type=_name)
    run.add_argument("--limit", type=_positive, help="ask at most this many new questions")
    run.add_argument("--judge-model", default=JUDGE_MODEL, help=f"default {JUDGE_MODEL}")
    run.add_argument(
        "--rejudge", action="store_true", help="judge all saved answers again (see --judge-model)"
    )
    show = commands.add_parser("report", help="the numbers of a run and its wrong answers")
    show.add_argument("name", type=_name)
    two = commands.add_parser("compare", help="what changed between two runs")
    two.add_argument("before", type=_name)
    two.add_argument("after", type=_name)
    return parser.parse_args(argv)


def _commit() -> str | None:
    git = shutil.which("git")
    if git is None:
        return None
    found = subprocess.run(  # noqa: S603 - a fixed command
        [git, "describe", "--always", "--dirty"],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=False,
    )
    return found.stdout.strip() or None


def open_run(args: argparse.Namespace, path: Path, settings: Settings) -> Run | None:
    """The saved run, or a new one; None (with a message) if it cannot be continued."""
    config = run_config(settings, judge_model=args.judge_model)
    if not path.exists():
        now = utcnow()
        return Run(name=args.name, started_at=now, updated_at=now, commit=_commit(), config=config)
    run = Run.load(path)
    if args.rejudge:
        run.config |= judge_config(args.judge_model)
        for record in run.records.values():
            record.correct = record.reason = None
    if changed := differences(run.config, config):
        print(f"{args.name!r} was started with something else, so it cannot be continued:")
        print("\n".join(f"- {line}" for line in changed))
        print("Use another name for a new run.")
        if all(line.startswith("judge:") for line in changed):
            print("Or add --rejudge: the saved answers are then only judged again.")
        return None
    return run


async def measure(
    settings: Settings,
    questions: Sequence[EvalQuestion],
    run: Run,
    path: Path,
    *,
    judge_model: str,
    limit: int | None,
) -> OutageError | None:
    bot = PacedLLM(settings.llm, transport=PacedTransport(max_wait_s=MAX_WAIT_S))
    judge = PacedLLM(
        settings.llm, model=judge_model, transport=PacedTransport(max_wait_s=MAX_WAIT_S)
    )
    progress = Progress(write=print, clock=time.monotonic, bot=bot, judge=judge)
    print("Preparing the documents and the shop data (about a minute) ...")
    # On Windows a database file may stay locked for a moment after it was closed.
    with tempfile.TemporaryDirectory(prefix="kbbot-eval-", ignore_cleanup_errors=True) as folder:
        try:
            async with open_world(settings, Path(folder), llm=bot) as container:
                evaluation = Evaluation(container=container, llm=bot, judge_llm=judge)
                return await run_questions(evaluation, questions, run, path, progress, limit=limit)
        finally:
            await bot.aclose()
            await judge.aclose()


def run_command(args: argparse.Namespace) -> int:
    settings = get_settings()
    if settings.llm.provider == "groq" and settings.llm.api_key is None:
        print("KBBOT_LLM__API_KEY is empty in .env")
        return 1
    path: Path = args.results / f"{args.name}.json"
    run = open_run(args, path, settings)
    if run is None:
        return 1
    questions = load_questions()
    stopped: OutageError | None = None
    if all(q.id in run.records and run.records[q.id].correct is not None for q in questions):
        print("This run is complete.")
    else:
        try:
            stopped = asyncio.run(
                measure(
                    settings, questions, run, path, judge_model=args.judge_model, limit=args.limit
                )
            )
        except KeyboardInterrupt:
            print("Stopped. Everything up to the last question is saved.")
    print("\n" + report(run, expected=len(questions)))
    if stopped is not None:
        print(f"\nStopped early: {stopped.model}: {stopped.detail}.")
        if stopped.blocked_for:
            print(f"It takes requests again in {stopped.blocked_for / 60:.0f} minutes.")
            print("A daily limit fills up slowly: better continue tomorrow.")
    complete = len(run.records) == len(questions) and all(
        r.correct is not None for r in run.records.values()
    )
    if not complete:
        print(f"\nTo continue: scripts\\eval.py run {args.name}")
        return STOPPED
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Bangla, whatever the console's code page is
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
    args = parse_args(argv)
    configure_logging("ERROR", json=False)
    if args.command == "run":
        return run_command(args)
    names = [args.name] if args.command == "report" else [args.before, args.after]
    runs: list[Run] = []
    for name in names:
        path = args.results / f"{name}.json"
        if not path.exists():
            known = ", ".join(sorted(p.stem for p in args.results.glob("*.json"))) or "none"
            print(f"There is no run {name!r}. Runs: {known}")
            return 1
        runs.append(Run.load(path))
    print(report(runs[0], expected=len(load_questions())) if len(runs) == 1 else compare(*runs))
    return 0


if __name__ == "__main__":
    sys.exit(main())
