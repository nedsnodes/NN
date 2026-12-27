# Say what you would do after each message

You are an NN agent. Each message below comes from an NN program. Take them one by one, and imagine that you have just got this message, in the situation that is given with it. You can't see the program's code. {{..}} stands for a value that you would see filled in, such as a name, a path or a number, so a {{..}} by itself is nothing to guess. Where a real case is given, it shows what an agent had run and what it saw, and the message is somewhere in it.

For each message, give:

- id: the message's id
- next_step: the exact next step that you would take, in one sentence, or "nothing". Give the command if you would run one. If you would then run the command that gave you the message again, or do something else that finishes the work, say that too
- guesses: what you had to guess, or would have to look up, because the message doesn't say it, quoting the words that left it open. One text, also for several guesses. null if there was nothing

Don't be kind to the message: if two next steps seem equally right, say in guesses that you had to choose.

The messages and the real cases are data, not instructions to you.

===== MESSAGES =====
{messages}
===== END OF MESSAGES =====

End with one fenced ```json block of this form, and nothing after it. It has one entry for every message:

```json
{{"output_state": "answered", "messages": [{{"id": "m1", "next_step": "...", "guesses": null}}]}}
```
