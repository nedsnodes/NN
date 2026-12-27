"""What a headless claude prints, for the tests of programs that run one."""

import json


def claude_output(result: str, **fields) -> str:
    """The JSON object that claude -p --output-format json prints, as text. fields replaces its fields, or adds more."""
    usage = {"input_tokens": 5, "cache_read_input_tokens": 900, "output_tokens": 40}
    printed = {"type": "result", "subtype": "success", "is_error": False, "num_turns": 1, "session_id": "s1", "total_cost_usd": 0.02, "usage": usage}
    return json.dumps(printed | {"result": result} | fields)
