---
name: proofloop
description: Write a Python function against plain-English rules the user approves first. Use when the user asks for calculation or decision logic in Python, such as refunds, pricing, limits, scheduling or permissions, or mentions proofloop or rules.
---

# proofloop

The user approves rules in plain English. You write the code. Hooks try to break each rule after every edit.

## Steps

1. Put the logic in a pure function in its own file: no files, network, clock or randomness.
2. Before writing the code, write `<module>.rules.toml` beside it. The format is below.
3. Show the user every rule, assumption and expected error in plain English. Do not show the expressions unless asked. Point out anything you guessed.
4. Ask the user to approve by typing `! {{proofloop}} approve --yes <file>`. Never run approve yourself. End your turn and wait.
5. Write `<module>.py`. Hooks report broken rules with an example. Fix the code, never the rules.
6. If a rule looks wrong, stop and say why. A changed rule needs approval again.
7. Finish with `{{proofloop}} check <file>` and give the user its results. Keep its words: PROVED, TESTED ONLY, FAILED and NOT CHECKED mean different things.

## Rule file

```toml
signature = "refund(paid: int, already_refunded: int, requested: int) -> int"

[[given]]            # assumed about inputs; not checked, so keep these few
text = "Already refunded is between zero and the amount paid"
check = "0 <= already_refunded <= paid"

[[raises]]           # must raise exactly when this is true
text = "A negative request is rejected"
error = "ValueError"
when = "requested < 0"

[[rule]]
id = "never-over-refund"
text = "Total refunded never goes above what the customer paid"
check = "already_refunded + result <= paid"

[[rule]]
id = "full-when-possible"
text = "The customer gets the full request when enough is left"
when = "requested <= paid - already_refunded"
check = "result == requested"
```

- Expressions use the parameters, `result` and basic built-ins such as `sum`, `len`, `all`, `min` and `max`.
- Types: `int`, `bool`, `str`, `float`, `list`, `tuple`, `dict`, `set`, `None`. Use integer cents for money.
- Say what must happen as well as what must not. "Never refund too much" alone is satisfied by always refunding 0.
- Do not copy the implementation into a rule. State a property a person can judge.
