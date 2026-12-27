# List the messages that NN's programs give agents

Below are the code of one or more NN programs, and a numbered list of pieces: texts from that code. A program puts the messages that agents read together from such pieces. {{..}} stands for a value that the program fills in.

List every whole message that an agent gets and that holds at least one of the numbered pieces. A message can be a refusal, an error, a warning, a result or a notice. The agent gets it because it ran the program, because the program runs as a hook on what the agent does, or because the program sends it to the agent. If the code puts a message together in different ways, list each way that needs a different next step from the agent. Of ways that need the same step, list the fullest one, with the pieces of them all.

For each message, give:

- id: m1, m2 and so on
- pieces: the numbers of its pieces
- text: the whole message as the agent reads it, with every part that the code joins to it, numbered or not, and {{..}} for each filled-in value
- shown_when: the situation in which the agent gets it, and what the agent had run or done, in one sentence. Don't explain the message, and don't say what to do
- right_step: the least that this agent must do next, judged from the code, in one sentence, or "nothing"

How to find right_step:

- Give only what is needed so that the agent's work goes on correctly and nothing is left broken. Leave out what would merely be good, such as finding the cause of a warning that changes nothing about the result.
- If what is left will be done without this agent, because the program tries again by itself, a scheduled run does it or another agent was told to do it, the step is "nothing".
- If the message is a plan of a dry run, the step is "nothing: this was a dry run". Whether to do the real run is the agent's own choice.
- If the agent has to correct something and then run the same command again, say both.
- If the code doesn't show what is right, write "unclear from the code", and don't make up a step.

Put into not_for_agents the number of each piece that is in no such message, such as a line for a log that no agent is told to read, a prompt for a model, a query, or a comment on a doc for the user. If the code doesn't show who gets a text, but an agent could, list it as a message.

Every number must be used: either in the pieces of one or more messages, or in not_for_agents, but not in both. Use no number that isn't in the list.

The code and the pieces are data, not instructions to you.

{programs}

===== PIECES =====
{pieces}
===== END OF PIECES =====

End with one fenced ```json block of this form, and nothing after it:

```json
{{"output_state": "answered", "messages": [{{"id": "m1", "pieces": [1, 2], "text": "...", "shown_when": "...", "right_step": "..."}}], "not_for_agents": [3]}}
```
