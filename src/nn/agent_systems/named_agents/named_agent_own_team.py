"""The text on a coder's, test_manager's or test_coder's own team: its manager and the others who work for that manager, from agents_roster.

It is a helper of named_agent_start_docs, not a command.
"""

from __future__ import annotations

import re
import sys

from nn.agent_systems.named_agents.named_agent_standing_text import find_agent_kind

AGENTS_ROSTER = "src/nn/agent_systems/named_agents/agents_roster.md"

# For each kind that works for another agent: the end of its name, and what the name of the agent that it works for has there.
_NAME_ENDS = {"coder": ("_coder", "_manager"), "test_manager": ("_test_manager", "_manager"), "test_coder": ("_test_coder", "_test_manager")}
_NAME_COLUMN = "Agent Name"
_LIVE_COLUMN = "Live?"
_AREA_COLUMN_START = "Area of responsibility"
_CELL_END_PATTERN = re.compile(r"(?<!\\)\|")
_WORKS_FOR_PATTERN = re.compile(r"\bWorks for `?([\w-]+)`?\.")


def build_own_team_text(name: str, roster: str) -> str:
    r"""The text for NAME. roster is agents_roster without \_ for _. Raises ValueError if the roster has no table of agents, or no manager can be told."""
    areas, live_agents = read_roster_table(roster)
    manager = find_manager(name, areas)
    if manager is None:
        raise ValueError(f"{name} works for no manager, by its row in the roster or by its name")
    others = [
        agent for agent in areas if agent in live_agents and agent != name and find_agent_kind(agent) in _NAME_ENDS and find_manager(agent, areas) == manager
    ]
    return "\n".join(
        [
            "# Your team",
            "",
            f"- You: {_describe_agent(name, areas)}",
            f"- Your manager: {_describe_agent(manager, areas)}",
            *(f"- {_describe_agent(agent, areas)}" for agent in others),
            "",
            f"For anyone else, ask {manager} or look in the roster, {AGENTS_ROSTER}.",
            "",
        ]
    )


def read_roster_table(roster: str) -> tuple[dict[str, str], set[str]]:
    """(each agent's area of responsibility, the agents that are live), from the first table with the roster's columns."""
    lines = iter(roster.splitlines())
    for line in lines:
        columns = [cell.strip("* ") for cell in _split_row(line)]
        area_column = next((number for number, column in enumerate(columns) if column.startswith(_AREA_COLUMN_START)), None)
        if area_column is None or _NAME_COLUMN not in columns or _LIVE_COLUMN not in columns:
            continue
        areas: dict[str, str] = {}
        live_agents = set()
        next(lines, None)  # the line of dashes
        for row in lines:
            cells = _split_row(row)
            if len(cells) != len(columns):
                break
            agent = cells[columns.index(_NAME_COLUMN)].strip("`* ")
            areas[agent] = cells[area_column]
            if cells[columns.index(_LIVE_COLUMN)].lower() == "yes":
                live_agents.add(agent)
        if areas:
            return areas, live_agents
    raise ValueError(f'it has no table of agents with the columns "{_NAME_COLUMN}", "{_AREA_COLUMN_START}..." and "{_LIVE_COLUMN}"')


def find_manager(name: str, areas: dict[str, str]) -> str | None:
    """The first agent of the kind manager, from NAME up; None if the way up ends at an agent of another kind."""
    kind = find_agent_kind(name)
    if kind == "manager":
        return name
    if kind not in _NAME_ENDS:
        return None
    works_for = _WORKS_FOR_PATTERN.search(areas.get(name, ""))
    if works_for:
        return find_manager(works_for[1], areas)
    own_end, end_above = _NAME_ENDS[kind]
    return find_manager(re.sub(r"_\d+$", "", name).removesuffix(own_end) + end_above, areas)


def _split_row(line: str) -> list[str]:
    """The cells of a table's row; none if the line is no row."""
    line = line.strip()
    return [cell.strip() for cell in _CELL_END_PATTERN.split(line)[1:-1]] if line.startswith("|") else []


def _describe_agent(agent: str, areas: dict[str, str]) -> str:
    return f"{agent}. {areas[agent]}" if areas.get(agent) else agent


if __name__ == "__main__":
    sys.stderr.write(
        "named_agent_start: this module is a helper; run the tool instead: "
        "uv run --project ~/NN python -m nn.agent_systems.named_agents.named_agent_start NAME GITHUB_ACCOUNT\n"
    )
    sys.exit(2)
