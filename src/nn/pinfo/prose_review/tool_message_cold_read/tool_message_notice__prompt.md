{count} message(s) of your programs misled an AI reader, or left it guessing. The reader saw each message as an agent does, without the code. For each one, look at the code, decide whether to change the message, and record your decision with the command at the end. The right step and the better wording come from a model that saw only part of the code, so they can be mistaken.

{findings}

## Record your decisions
Run this once for each decision, with only the IDs that it holds for:
{command} record_decision {ids} --decision DECISION --reason TEXT
- accepted: you have changed the message, or will
- declined: the finding is right, but not worth a change
- mistaken: the finding is wrong
--reason is optional. If a program isn't yours, pass its finding on to the owner.
