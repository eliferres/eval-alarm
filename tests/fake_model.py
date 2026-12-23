"""A stand-in model for the tests: no network, no randomness.

FAKE_ANSWERS names a JSON list of answers handed out in order, one per call; the position is kept in
FAKE_ANSWERS + ".n". Every prompt received is appended to FAKE_ANSWERS + ".prompts", so a test can
see what was sent. Some answers act instead of printing:

  !fail TEXT  exits 3 with TEXT on stderr ("model unavailable" when TEXT is left out)
  !latin TEXT prints TEXT in Latin-1, so that it is not UTF-8
  !hang       writes its process id to FAKE_ANSWERS + ".pid" and sleeps past any test's timeout
  !stray      as !hang, after it prints "partial" and starts a process that leaves its group but
              keeps the pipes open
  !parent     as !hang, after it starts a process in its own group, whose id goes to
              FAKE_ANSWERS + ".child"
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path


def next_answer(answers: Path) -> str:
    position = Path(f"{answers}.n")
    n = int(position.read_text(encoding="utf-8")) if position.exists() else 0
    position.write_text(str(n + 1), encoding="utf-8")
    return str(json.loads(answers.read_text(encoding="utf-8"))[n])


def main() -> None:
    answers = Path(os.environ["FAKE_ANSWERS"])
    prompt = sys.stdin.read()
    with open(f"{answers}.prompts", "a", encoding="utf-8") as file:
        file.write(json.dumps({"argv": sys.argv[1:], "prompt": prompt}) + "\n")
    answer = next_answer(answers)
    if answer.startswith("!fail"):
        print(answer[len("!fail ") :] or "model unavailable", file=sys.stderr)
        sys.exit(3)
    if answer.startswith("!latin"):
        sys.stdout.buffer.write(answer[len("!latin ") :].encode("latin-1"))
        return
    if answer == "!stray":
        print("partial", flush=True)
        subprocess.Popen(["sleep", "8"], start_new_session=True)
    if answer == "!parent":
        child = subprocess.Popen(["sleep", "30"])
        Path(f"{answers}.child").write_text(str(child.pid), encoding="utf-8")
    if answer in ("!hang", "!stray", "!parent"):
        Path(f"{answers}.pid").write_text(str(os.getpid()), encoding="utf-8")
        time.sleep(30)
    print(answer)


if __name__ == "__main__":
    main()
