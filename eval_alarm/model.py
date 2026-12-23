"""One call to the model: a command that reads a prompt on stdin and prints its answer."""

from __future__ import annotations

import os
import signal
import subprocess
from collections.abc import Sequence
from contextlib import suppress
from typing import NamedTuple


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
    try:
        model = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except OSError as error:
        return Answer("", f"could not start {argv[0]} ({error.strerror})")
    except ValueError as error:  # a NUL byte in the command, say
        return Answer("", f"could not start {argv[0]} ({error})")
    with model:
        try:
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
