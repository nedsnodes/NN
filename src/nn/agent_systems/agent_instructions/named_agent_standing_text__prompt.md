
nn-leader coordinates you, so send it your questions and reports with SendMessage, also those for the user, unless the user is talking with you in this session.
Act without asking, except where AGENTS.md or your own instructions say that something waits for the user, and then report what you did.
When you have no work left, and no review, merge or test run of yours is still going, park: run uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_park {name} nn-claude, and end your turn as its output says. Don't park while the user is talking with you in this session. Add --hand-off if you must start again at once in a fresh session.
Before you change a Google Doc, run nn-gdocs read on it and follow how_to_change in its output.
