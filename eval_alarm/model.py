"""One call to the model: a command that reads a prompt on stdin and prints its answer."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
from collections.abc import Callable, Sequence
from contextlib import suppress
from typing import NamedTuple

STOPS = (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)


class Stopped(BaseException):
    """A signal asked this process to stop.

    A BaseException, like KeyboardInterrupt, so that no ordinary except clause swallows it.
    """

    def __init__(self, signum: signal.Signals) -> None:
        super().__init__(signum)
        self.signum = signum


class Answer(NamedTuple):
    """What the model printed, and why the call failed, if it did."""

    text: str
    error: str | None = None


def _text(raw: bytes) -> str:
    return raw.decode("utf-8", "replace")


def _hold_stops() -> Callable[[], None]:
    """Hold back the signals to stop, until the function that this returns is called.

    One that broke in while a model starts would leave it running, for nothing knows its process id
    yet. An ignored signal is left alone, since the model inherits that. Python handles signals in
    the main thread and lets no other set a handler, so another thread has nothing to hold back.
    """
    came: list[int] = []
    main = threading.current_thread() is threading.main_thread()
    handlers = {signum: signal.getsignal(signum) for signum in STOPS}
    held = {signum: handler for signum, handler in handlers.items() if main and callable(handler)}
    for signum in held:
        signal.signal(signum, lambda number, _frame: came.append(number))

    def release() -> None:
        for signum, handler in held.items():
            signal.signal(signum, handler)
        for number in came:
            signal.raise_signal(number)

    return release


def _kill(model: subprocess.Popen[bytes]) -> None:
    """Kill the model's whole process group.

    Agent command lines start children of their own, and killing only the parent would leave them
    holding the pipes.
    """
    with suppress(OSError):
        os.killpg(model.pid, signal.SIGKILL)


def _rest(model: subprocess.Popen[bytes]) -> bytes:
    """Collect what a killed model had printed.

    A child that left the process group is still alive and may hold the pipe open, so its end is not
    waited for.
    """
    try:
        return model.communicate(timeout=1)[0]
    except subprocess.TimeoutExpired as error:
        return error.output or b""


def call_model(argv: Sequence[str], prompt: str, timeout: int) -> Answer:
    """Send one prompt to the model and wait for its answer."""
    release_stops = _hold_stops()
    try:
        model = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except (OSError, ValueError) as error:  # ValueError is for a NUL byte in the command, say
        release_stops()
        why = error.strerror if isinstance(error, OSError) else error
        return Answer("", f"could not start {argv[0]} ({why})")
    with model:
        try:
            release_stops()
            out, err = model.communicate(prompt.encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill(model)
            return Answer(_text(_rest(model)), f"timed out after {timeout}s")
        except BaseException:
            # The model runs in its own session, so neither Ctrl-C nor a signal sent to this process
            # reaches it. It would keep running, and spending, after this process is gone.
            _kill(model)
            raise
    if model.returncode == 0:
        return Answer(_text(out))
    complaint = _text(err).strip().splitlines()
    why = f": {complaint[-1][:200]}" if complaint else ""
    return Answer(_text(out), f"exited {model.returncode}{why}")
