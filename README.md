# proofloop

You approve rules in plain English. Claude Code writes the Python. After every edit, proofloop tries to break each rule and sends any failing example back to Claude.

"proofloop" is a placeholder name: it is already taken on PyPI.

## Try it

```bash
python3.12 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/proofloop check examples/refund
```

The example has a bug on purpose:

```
FAILED       Total refunded never goes above what the customer paid
             Example: paid=1, already_refunded=1, requested=1
             Got: returned 1
```

To see it pass, change the last line of `examples/refund/refund.py` to `return min(requested, paid - already_refunded)`.

`examples/split_bill` is a finished example with no known failures: it splits a bill in cents, plus tip, so that the shares add up exactly. Check it with `--seconds 30`: at the default limit, two of its rules can run out of time.

## Use it with Claude Code

```bash
.venv/bin/proofloop init /path/to/project
```

Restart Claude Code in that project and describe a function. Claude drafts rules and shows them to you. You approve them, then Claude writes code until the rules hold.

`init` adds a skill and three hooks:

- **After an edit:** checks the matching rules and reports failures to Claude.
- **Before Claude stops:** checks all rules, and sends Claude back once if any fail.
- **Before a command or edit:** refuses attempts by Claude to approve rules.

## What the results mean

| Result | Meaning |
|---|---|
| PROVED | CrossHair explored every path of the code and found no failure. This trusts CrossHair and its solver. |
| TESTED ONLY | Random inputs and a symbolic search found no failure, but did not cover everything. |
| FAILED | A real input breaks the rule. The example was run on your actual function. |
| NOT CHECKED | No answer, with the reason. |

Code that uses floats, `/`, `**` or imports is never marked PROVED.

proofloop also warns when rules are too weak, for example when a function that always returns 0 would pass them all.

`check` exits with 0 when all rules hold, 1 when one fails, and 3 when something was not checked or approved.

## Limits

- One top-level function per rule file, with built-in types only.
- The function must be pure. File writes, network access and starting programs are blocked during a check, but this is not a sandbox. Do not run it on untrusted code.
- A proof covers the written rule. If the rule is wrong or missing, the code can still be wrong.
- Loops and lists usually end as TESTED ONLY.
- An endless loop that only a rare input triggers can be missed.
- NaN and infinity are not tried.
- The approval block is a guard rail. A determined agent could get around it, so review changes to `.proofloop/approvals.json`.
- macOS and Linux only.

## How it works

`rules.py` loads rules and tracks approval. `check.py` starts one process per rule. `worker.py` runs [Hypothesis](https://hypothesis.readthedocs.io), then [CrossHair](https://github.com/pschanely/CrossHair). `hooks.py` connects this to Claude Code.

The idea of a verifier in the agent loop follows Midspiral's [lemmafit](https://github.com/midspiral/lemmafit) and [LemmaScript](https://github.com/midspiral/LemmaScript). No code was copied from them.
