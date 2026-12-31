"""A Hugging Face transfer that carries on whatever its progress callbacks raise, as Xet can.

`download` stands in for `hf_hub_download`. A spawned download process inherits neither that
nor the network guard of the tests, so `worker` puts it in place there first."""

import logging
import os
import signal
import time
from pathlib import Path

from jumpseat.diagnostics import redacted


class StuckHub:
    """What happened to the transfers, kept in files that every process can see."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def started(self) -> list[str]:
        started = self.folder / "started"
        return started.read_text().splitlines() if started.exists() else []

    def completed(self, name: str) -> bool:
        return (self.folder / name).exists()


def download(repo, filename, *, local_files_only=False, tqdm_class=None):
    if local_files_only:
        from huggingface_hub.errors import LocalEntryNotFoundError

        raise LocalEntryNotFoundError("not cached")
    folder = Path(os.environ["STUCK_HUB"])
    if (folder / "full-disk").exists():
        signed = "https://cdn.example/file?X-Amz-Signature=sk-secret"
        # The Hub itself logs the address it is retrying, signature and all.
        logging.getLogger("huggingface_hub.utils._http").warning("Retrying GET %s", signed)
        raise RuntimeError(f"{signed}: No space left on device (os error 28)")
    if (folder / "deaf").exists():  # as if in native code: only killing the process ends it
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    with (folder / "started").open("a") as started:
        print(filename, file=started)
    try:
        with tqdm_class(total=200) as progress:
            for _ in range(200):  # bounded, so that a failing test still ends: about 4 s
                try:
                    progress.update(1)
                except Exception as error:
                    logging.getLogger(__name__).warning("The transfer goes on", exc_info=redacted(error))
                if (folder / "finish").exists():
                    break
                time.sleep(0.02)
    finally:
        (folder / "left").touch()  # not reached when the process is killed
    (folder / filename).write_bytes(b"model")
    return str(folder / filename)


def worker(report, repo, name):
    import huggingface_hub

    from jumpseat.model import server

    huggingface_hub.hf_hub_download = download
    return server._download_worker(report, repo, name)
