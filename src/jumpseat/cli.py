"""The `jumpseat` command. Imports happen inside the commands, so --help is instant."""
from __future__ import annotations

import argparse
import sys

EXIT = {"done": 0, "unverified": 0, "stopped": 130}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="jumpseat",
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
    login = commands.add_parser("login", help="sign in with ChatGPT or OpenRouter in your browser")
    login.add_argument("provider", nargs="?", choices=["chatgpt", "openai", "openrouter"],
                       help="which service to sign in to (defaults to what [cloud] uses)")
    logout = commands.add_parser("logout", help="remove stored sign-in credentials from the Keychain")
    logout.add_argument("provider", nargs="?", choices=["chatgpt", "openai", "openrouter"],
                        help="which service to sign out of (defaults to what [cloud] uses)")
    listen = commands.add_parser("listen", help="turn a WAV file into text")
    listen.add_argument("file")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    command = {"do": do_command, "doctor": doctor_command, "listen": listen_command,
               "see": see_command, "key": key_command, "login": login_command,
               "logout": logout_command}.get(args.command, app_command)
    try:
        return command(args)
    except KeyboardInterrupt:
        print("\nStopped.", file=sys.stderr)
        return 130
    except Exception as error:
        if not expected(error):
            raise
        print(f"jumpseat: {error}", file=sys.stderr)
        return 1


def expected(error: Exception) -> bool:
    """Problems with a message written for the user. Anything else is a bug: show the traceback."""
    names = {c.__name__ for c in type(error).__mro__}
    return bool(names & {"VoiceError", "ModelError", "DesktopError", "UserError", "SettingsError"})


def app_command(args: argparse.Namespace) -> int:
    from .app import run

    return run(dry_run=args.dry_run)


def do_command(args: argparse.Namespace) -> int:
    from contextlib import suppress

    from . import app
    from .desktop.base import ask_after_request
    from .ui import single, terminal
    from .ui.terminal import UserError

    request = " ".join(args.request).strip()
    if not request:
        raise UserError('Say what to do, for example: jumpseat do "open Safari"')
    if problem := app.permission_problem():
        raise UserError(problem)
    lock = single.acquire()
    if lock is None:
        raise UserError("Jumpseat is already running. Quit it first.")

    chosen = app.ChosenModel()

    def make_agent(desktop, model, on_event, confirm):
        never = chosen.reload_never() if model is None else chosen.never
        return app.make_agent(desktop, model, on_event, confirm, args.approve, args.dry_run, never=never)

    try:
        desktop = app.make_desktop()
        outcome = terminal.run(request, desktop=desktop, server=chosen,
                               make_agent=make_agent, make_watcher=app.make_watcher,
                               wait=args.wait)
        print(terminal.describe(outcome), flush=True)
        if not args.dry_run and outcome.status in ("done", "unverified"):
            # Keep the one-shot process alive until macOS has finished asking.
            with suppress(KeyboardInterrupt):
                if permission := ask_after_request(desktop):
                    permission.join()
    finally:
        lock.unlock()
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
    from .ui.terminal import UserError

    cloud = settings.load().cloud
    if cloud.auth == "chatgpt":
        raise UserError('[cloud] uses auth = "chatgpt". Run “jumpseat login” to sign in with '
                        'ChatGPT, or set auth = "key" to store an API key.')
    host = cloud.host
    if sys.stdin.isatty():
        typed = ask_key(host)
    else:
        typed = sys.stdin.buffer.read().decode("ascii", errors="replace")
    key.store(cloud.key_account, typed.strip())
    print(f"The key for {host} is in the Keychain.")
    return 0


def _login_provider(explicit: str | None, cloud: object) -> str:
    from .model.client import _provider
    from .ui.terminal import UserError

    if explicit in ("chatgpt", "openai"):
        return "chatgpt"
    if explicit == "openrouter":
        return "openrouter"
    if getattr(cloud, "auth", "") == "chatgpt" or _provider(getattr(cloud, "host", "")) == "openai":
        return "chatgpt"
    if _provider(getattr(cloud, "host", "")) == "openrouter":
        return "openrouter"
    raise UserError("Browser sign-in works for ChatGPT and OpenRouter. Run "
                    "“jumpseat login chatgpt” or “jumpseat login openrouter”, "
                    "or use “jumpseat key” for an API key.")


def login_command(args: argparse.Namespace) -> int:
    from . import settings
    from .model import oauth

    cloud = settings.load().cloud
    provider = _login_provider(args.provider, cloud)

    def show_url(url: str) -> None:
        label = "ChatGPT" if provider == "chatgpt" else "OpenRouter"
        print(f"Opening your browser to sign in with {label}...", flush=True)
        print(f"If the browser doesn’t open, visit:\n{url}", flush=True)

    if provider == "chatgpt":
        _, models = oauth.login_chatgpt(on_url=show_url)
        print("Signed in with ChatGPT. Credentials are stored in the macOS Keychain.")
        if models:
            names = ", ".join(slug for slug, _ in models[:10])
            more = f" (+{len(models) - 10} more)" if len(models) > 10 else ""
            print(f"Available models: {names}{more}")
        if cloud.auth != "chatgpt" or cloud.host != "api.openai.com":
            print("\nTo use ChatGPT in ~/.config/jumpseat/config.toml, set under [cloud]:")
            print('  address = "https://api.openai.com/v1"')
            print('  auth = "chatgpt"')
            if models:
                print(f'  model = "{models[0][0]}"')
        return 0

    host = oauth.login_openrouter(on_url=show_url)
    print(f"Signed in with OpenRouter. The key for {host} is in the macOS Keychain.")
    if cloud.host != host:
        print("\nTo use OpenRouter in ~/.config/jumpseat/config.toml, set under [cloud]:")
        print('  address = "https://openrouter.ai/api/v1"')
        print('  auth = "key"')
    return 0


def logout_command(args: argparse.Namespace) -> int:
    from . import settings
    from .model import key, oauth

    cloud = settings.load().cloud
    service = settings.service_for_address(cloud.address)
    explicit = args.provider
    if explicit in ("chatgpt", "openai") or (
        explicit is None and (cloud.auth == "chatgpt" or (service and service.id == "openai"))
    ):
        removed = oauth.logout_chatgpt()
        print("Signed out of ChatGPT." if removed else "No ChatGPT sign-in was stored.")
        return 0
    if explicit == "openrouter" or (explicit is None and service and service.id == "openrouter"):
        removed = oauth.logout_openrouter()
        print("Removed the OpenRouter key from the Keychain." if removed
              else "No OpenRouter key was stored.")
        return 0
    removed = key.delete(cloud.key_account)
    print(f"Removed the key for {cloud.host} from the Keychain." if removed
          else f"No key for {cloud.host} was stored.")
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
    from .settings import read_existing
    from .voice.audio import read_wav
    from .voice.speech import open_speech_model
    from .voice.vad import SpeechTrimmer

    speech_model = open_speech_model(read_existing().speech)
    try:
        text = speech_model.transcribe(SpeechTrimmer().trim(read_wav(args.file)))
    finally:
        speech_model.close()
    if not text:
        print("No speech was found in this file.", file=sys.stderr)
        return 1
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
