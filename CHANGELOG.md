# Changelog

All notable changes to this project are documented in this file. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Type hints ship with the package (`py.typed`).
- A closed terminal stops the model call in flight and exits 129. Before, the model kept running. A run started with `nohup` goes on.

### Changed

- A case is sent with the line ends that its file has. Before, Windows line ends became plain ones.
- A case may not be called `node_modules`, since no folder of that name is covered. Before, `verify` passed an edit to it.
- `NaN` and `Infinity` are not JSON: an answer that holds one scores 0 under the `json` scorer, and `suite.json` and `expected.json` may not hold one.
- `expected.json` may hold only what its scorer reads, and a `description`, as `suite.json` already does. A misspelled key used to be ignored: with `field` for `fields`, any JSON answer scored 1.
- A fenced JSON answer with Windows line ends is unwrapped like any other.
- A line of `results.jsonl` whose mean or spread is not a number from 0 to 1, or whose `failed` is not a count, is skipped and reported as unreadable.
- `timeout` is at most 2147483 seconds, the longest wait the system takes. A longer one used to stop the run with a traceback after its calls were reserved.
- A usage error is one line on stderr, as every other error is.
- Control characters in names and in the model's messages are shown as escapes.

### Fixed

- Two runs started at the same moment could both pass the budget check, because the lock was let go before the reservation reached the file.
- Calls dated by a clock that was behind count against the budget when they come after a call of this week.
- A run whose results could not be recorded is refused before any call. Before, it was refused after all of them.
- A run with no place for its answers uses no budget. Before, its calls were counted and none was made.
- An answer that cannot be saved is a warning, and the run goes on. Before, the run stopped there and was lost.
- A record that `results.jsonl` cannot take is shown whole in the error. Before, it was lost, and a part of it could stay in the file.
- A run goes on and is recorded when its output is closed (`| head`) or cannot show a character. Before, it stopped part way and was lost.
- A covered folder that cannot be opened is an error. Before, it was skipped and `verify` passed.
- An edit saved while a run starts is sent to the model or reported by `verify`. Before, it could be neither.
- `verify` notices when a second way to a covered folder, through a link, appears, goes or leads elsewhere. A suite with one reads as stale until it is scored once more.
- A move of exactly the margin raises no alarm. Before, rounding could raise one.
- A pattern that refuses an answer for its length or for a kind of character, such as `^.{0,280}$` or `^\D*$`, can be used. Before, it was refused as one that matches any answer. One such as `^(?!Sorry)` still is: put `^Sorry` under `must_not`.
- Two suites that cover the folder they share no longer make each other stale with every run.
- A suite named twice in one command keeps the answers of both runs.
- A model that leaves a process of its own behind no longer holds the run up after a timeout.
- A run stopped in the first moment of a call stops the model too. Before, the model could go on.
- A named pipe in a covered folder, or in place of `suite.json`, the template or a file of a case, no longer hangs the command.
- A covered folder with no file in it is refused as empty. Before, the message said that it did not exist.
- A case folder whose name ends in a newline is refused, as the rule for names says.
- A `suite.json` that is a link to a missing file is an error. Before, the defaults were used.
- A `scorer` or a `shape` type that is a list or an object, JSON nested too deeply, a pattern too large to compile, a blank `--cmd` and a NUL byte in a command or in the path of the template are reported in one line or scored. Before, each ended in a traceback.
- The re-score command that `verify` prints can be pasted when the path has a space in it.

## [0.1.0] - 2026-10-02

### Added

- `eval-alarm run` sends every case of one or more suites to any model command that reads stdin, several times each, and scores each answer.
- Four deterministic scorers for a case's expected.json: `exact`, `contains`, `regex` and `json`, each scoring the share of its checks that pass.
- A prompt template per suite, with a `{{case}}` placeholder each case's text fills.
- A budget of model calls per rolling seven days, checked against the whole planned run before the first call; `--dry` prints the plan and the arithmetic.
- Failed or timed-out calls are recorded with their reason and kept out of the scores; `check` reports a run with any failed call as INCOMPLETE and exits 1, and such a run never joins a baseline or satisfies `verify`.
- Every run is appended to the suite's `results.jsonl`, and every answer is kept on disk for reading.
- `eval-alarm check` raises DROP, SLIDE and WIDER alarms against the suite's own recent runs, and reports "baseline building" until there are enough of them.
- A warning when a suite is too small for its alarm margins, so that one wrong answer could raise an alarm on its own.
- `eval-alarm verify` fails when a file the suite covers (its template, its own cases and suite.json, and any `covers` paths) changed since its last scored run, naming the file.
- `--json` output for `check` and `verify`, and exit codes 0, 1 and 2 for CI; Ctrl-C or SIGTERM stops the model call in flight and exits 130 or 143.
- An offline demo suite with a stand-in model, replayed by the test suite on every push.
