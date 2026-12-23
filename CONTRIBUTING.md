# Contributing

Welcome:

- A new scorer, if it is deterministic (same answer, same score, no model
  or network involved) and its settings are checked by `validate()` so a
  broken expected.json stops a run before any call is spent.
- Bug reports where an alarm fired on a run that was fine, or stayed quiet
  on one that was not. The suite's `results.jsonl` lines make the best
  reproduction.
- Fixes to anything the README claims that turns out not to be true.

Ground rules: the package stays standard library only and runs on Python
3.9. Every behaviour change comes with a test, and every test that needs a
model uses the fake in `tests/fake_model.py`, never a real one.

Run the suite with `python -m unittest discover -s tests -v`. CI also runs
`ruff check .`, `ruff format --check .`, strict `mypy` and a coverage floor.
`pip install --group dev` installs the pinned versions it uses; that needs
Python 3.11 and pip 25.1 or newer. Their settings are in `pyproject.toml`.

If a change alters what the demo prints, regenerate the transcript with
`UPDATE_DEMO_TRANSCRIPT=1 python -m unittest discover -s tests -p test_demo_transcript.py`
and say so in the pull request. The picture in the README is drawn from that
file.
