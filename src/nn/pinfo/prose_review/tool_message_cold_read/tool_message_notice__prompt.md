{count} message(s) of your programs misled an AI reader, or left it guessing. The reader saw each message as an agent does, without the code. For each one, look at the code, decide whether to change the message, and record your decision with the command at the end. The right step comes from a model that saw only part of the code, and the better wording from one that saw no code, so both can be mistaken.

{findings}

## Record your decisions
Run this once for each decision, with only the IDs that it holds for, separated by spaces:
{command} record_decision {ids} --decision DECISION [--reason TEXT]
- accepted: you have changed the message, or will, in whatever words
- declined: the finding is right, but not worth a change
- mistaken: the message is clear enough as it is
If a program isn't yours, send its finding and this command to the owner, who then records the decision.
