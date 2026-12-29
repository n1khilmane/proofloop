# Benchmark

**Question:** does proofloop find bugs that Claude's own tests miss?

## Plan, fixed before any run

1. `tasks.toml` holds 20 small function requests.
2. In one session, Claude writes the function and its own tests, runs them, and fixes problems. It does not know about proofloop.
3. In a separate session, Claude Opus 5.6 writes rules from the same request. It never sees the code.
4. Code that passes its own tests is checked with proofloop.
5. Every failure is judged against the wording of the request:
   - **Real bug:** the request clearly says otherwise.
   - **Wrong rule:** the rule says something the request does not. This counts as a false alarm.
   - **Unclear:** the request can be read both ways. This does not count as a bug.

Two models write code: Claude Sonnet 5.6 and Claude Haiku 5.5. They are scored separately.

**Pass mark, for each model:** at least 3 of 20 functions with a real bug, and at most 1 with a false alarm.

Sessions run with `--safe-mode`, so personal instructions, plugins and hooks do not affect them.
