"""Records of a session's transcript, in the form in which Claude Code writes them, for the tests of what reads a talk from it."""


def says(content, stop_reason=None, **fields):
    """A record of the agent's. Its turn goes on after a tool call, or with the stop_reason tool_use, and otherwise ends."""
    stop_reason = stop_reason or ("tool_use" if any(block["type"] == "tool_use" for block in content) else "end_turn")
    return {"type": "assistant", "message": {"role": "assistant", "content": content, "stop_reason": stop_reason}, **fields}


def hears(text, sender="agy_manager", address="uds:/tmp/1.sock"):
    """A message from another agent, as Claude Code records it. Without a sender's name it has only an address."""
    from_name = f' from-name="{sender}"' if sender else ""
    message = f'<cross-session-message from="{address}"{from_name} from-mode="bypass">\n{text}\n</cross-session-message>'
    return {
        "type": "user",
        "message": {"role": "user", "content": f"Another Claude session sent a message:\n{message}"},
        "origin": {"kind": "peer", "from": address, "body": text, **({"name": sender} if sender else {})},
        "isMeta": True,
    }


def writes(text, stop_reason="end_turn"):
    return says([{"type": "text", "text": text}], stop_reason)


def works(text):
    """What the agent writes before it goes on with its turn."""
    return writes(text, "tool_use")


def types(text):
    return {"type": "user", "message": {"role": "user", "content": text}, "origin": {"kind": "human"}}


def is_never_read(text):
    """A message that Claude Code queued and never passed on to the session."""
    return {"type": "queue-operation", "operation": "enqueue", "content": text}


def is_read_at_work(text):
    """A message that the user typed while the agent worked, and that it got in the same turn."""
    return {"type": "attachment", "attachment": {"type": "queued_command", "prompt": text, "origin": {"kind": "human"}}}


def of_agent(text):
    """A message from another agent as it stands in the queue."""
    return hears(text)["message"]["content"].split("\n", 1)[1]


A_CALL = says([{"type": "tool_use", "name": "Bash", "input": {"command": "GONE"}}])
A_SENT_MESSAGE = says([{"type": "tool_use", "name": "SendMessage", "input": {"to": "agy_manager", "message": "GONE"}}])
AN_INTERRUPTION = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user for tool use]"}]}}


def is_compacted(summary):
    """What Claude Code writes at a compaction: the record of the compaction, an attachment, and the summary, which looks like the user's."""
    compaction = {"type": "system", "subtype": "compact_boundary", "content": "Conversation compacted", "compactMetadata": {"trigger": "auto"}}
    date = {"type": "attachment", "attachment": {"type": "date", "date": "2027-01-01"}}
    content = f"This session is being continued from a previous conversation that ran out of context. {summary}"
    marks = {"isVisibleInTranscriptOnly": True, "isCompactSummary": True, "turnOrigin": "human"}
    return [compaction, date, {"type": "user", "message": {"role": "user", "content": content}, **marks}]
