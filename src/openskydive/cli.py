"""The `openskydive` command. Imports happen inside the commands, so --help is instant."""
from __future__ import annotations

import argparse
import sys

EXIT = {"done": 0, "unverified": 0, "stopped": 130}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="openskydive",
        description="Say or type what you want done on this computer. By default a cloud model "
                    "decides each step, and the text of the window in front is sent to it.",
        epilog="Without a command, the floating panel starts.",
    )
    p.add_argument("--dry-run", action="store_true", help="show what would be done, do nothing")
    commands = p.add_subparsers(dest="command", metavar="command")
    do = commands.add_parser("do", help="run one typed request from the terminal")
    do.add_argument("request", nargs="+", help='for example "open Safari"')
    do.add_argument("--dry-run", action="store_true", default=argparse.SUPPRESS,
                    help="show what would be done, do nothing")
    do.add_argument("--approve", choices=["some", "nothing"], default="some",
                    help="ask before serious actions (some, the default) or never (nothing)")
    do.add_argument("--wait", type=float, default=0, metavar="SECONDS",
                    help="time to switch to another app first")
    see = commands.add_parser("see", help="list what can be read in the front app, do nothing")
    see.add_argument("--wait", type=float, default=4, metavar="SECONDS",
                     help="time to switch to the app first (default 4)")
    commands.add_parser("doctor", help="check permissions, models and memory")
    commands.add_parser("key", help="store the key of the cloud service in the macOS Keychain")
    listen = commands.add_parser("listen", help="turn a WAV file into text")
    listen.add_argument("file")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    command = {"do": do_command, "doctor": doctor_command, "listen": listen_command,
               "see": see_command, "key": key_command}.get(args.command, app_command)
    try:
        return command(args)
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
    except Exception as error:
        if not expected(error):
            raise
        print(f"openskydive: {error}", file=sys.stderr)
        return 1


def expected(error: Exception) -> bool:
    """Problems with a message written for the user. Anything else is a bug: show the traceback."""
    names = {c.__name__ for c in type(error).__mro__}
    return bool(names & {"VoiceError", "ModelError", "DesktopError", "UserError", "SettingsError"})


def app_command(args: argparse.Namespace) -> int:
    from .app import run

    return run(dry_run=args.dry_run)


def do_command(args: argparse.Namespace) -> int:
    from . import app
    from .ui import single, terminal
    from .ui.terminal import UserError

    request = " ".join(args.request).strip()
    if not request:
        raise UserError('Say what to do, for example: openskydive do "open Safari"')
    if problem := app.permission_problem():
        raise UserError(problem)
    lock = single.acquire()
    if lock is None:
        raise UserError("OpenSkydive is already running. Quit it first.")

    chosen = app.ChosenModel()

    def make_agent(desktop, model, on_event, confirm):
        return app.make_agent(desktop, model, on_event, confirm, args.approve, args.dry_run,
                              never=chosen.never)

    try:
        outcome = terminal.run(request, desktop=app.make_desktop(), server=chosen,
                               make_agent=make_agent, make_watcher=app.make_watcher,
                               wait=args.wait)
    finally:
        lock.unlock()
    print(terminal.describe(outcome))
    return EXIT.get(outcome.status, 1)


def see_command(args: argparse.Namespace) -> int:
    """Only reads, and only prints: nothing is stored and no model runs."""
    import time

    from . import app
    from .desktop.base import observe_page
    from .ui.see import describe
    from .ui.terminal import UserError

    if problem := app.permission_problem():
        raise UserError(problem)
    desktop = app.make_desktop()
    try:
        print(f"Reading the front app in {args.wait:g} seconds. Switch to it now.", flush=True)
        time.sleep(max(0, args.wait))
        print(describe(observe_page(desktop)))
    finally:
        desktop.close()
    return 0


def key_command(args: argparse.Namespace) -> int:
    """The key goes from the prompt, or a pipe, to the Keychain and is never printed."""
    from . import settings
    from .model import key

    host = settings.load().cloud.host
    if sys.stdin.isatty():
        typed = ask_key(host)
    else:
        typed = sys.stdin.buffer.read().decode("ascii", errors="replace")
    key.store(host, typed.strip())
    print(f"The key for {host} is in the Keychain.")
    return 0


def ask_key(host: str) -> str:
    import getpass
    import warnings

    from .ui.terminal import UserError

    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)  # it would show the key
        try:
            return getpass.getpass(f"Paste the key for {host} (it stays hidden): ")
        except (EOFError, UnicodeError):
            return ""
        except getpass.GetPassWarning:
            raise UserError("This terminal can’t hide what is typed. Use another one.") from None


def doctor_command(args: argparse.Namespace) -> int:
    from .ui.doctor import check_all, report

    text, ready = report(check_all())
    print(text)
    return 0 if ready else 1


def listen_command(args: argparse.Namespace) -> int:
    from .voice.audio import read_wav
    from .voice.stt import Transcriber
    from .voice.vad import SpeechTrimmer

    text = Transcriber().transcribe(SpeechTrimmer().trim(read_wav(args.file)))
    if not text:
        print("No speech was found in this file.", file=sys.stderr)
        return 1
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
