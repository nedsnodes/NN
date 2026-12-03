# NN directory structure

Working draft for review. NN has its own repository and will use Python. Settle the layout and naming before adding modules.

## Proposed layout

Give each workflow one directory under `machines/`. Keep its machine definition, workflow-specific nodes, prompts, and tests together so a reader can understand one workflow in one place. The tree shows where files would go as we build.

```text
NN/
  README.md
  AGENTS.md
  docs/
    directory-structure.md
  machines/
    background-work-handoff/
      machine.json
      nodes/
        check_background_task.py
      tests/
        test_machine.py
        test_check_background_task.py
  nodes/    # Nodes shared by multiple machines
  runner/   # Code that runs and resumes machines
```

Start a node inside the workflow that uses it. Move it to top-level `nodes/` when a second workflow needs the same job. Keep run records and logs outside the tracked source tree.

## Naming

| Item | Convention | Example |
| --- | --- | --- |
| Machine and step IDs | Lowercase words joined by hyphens. The machine ID matches its directory. Name a step for the work it does. | `background-work-handoff`, `check-background-task` |
| Output states | Name the result in lowercase, using hyphens between words. | `running`, `finished`, `could-not-run` |
| Python and tests | Use `snake_case` and the `test_` prefix for tests. | `check_background_task.py`, `test_check_background_task.py` |
| Node prompts | Put the prompt beside the implementation with the same stem and a `.prompt.md` suffix. | `review_change.py`, `review_change.prompt.md` |

## Formalize as each workflow moves

- **A machine owns the order.** Its `machine.json` declares the starting step, the steps it can run, and where each output state leads. The runner records where a machine is waiting so it can resume when an event or a person's answer arrives.
- **A node owns one job.** It runs independently with typed JSON input and output. Its `output_state` names one result from a fixed list. Record any side effects and whether the job can safely run again after interruption. That gives us a boundary we can test as we clean up each piece.
- **Keep prompts at the point of judgment.** Add a prompt beside the node that uses it. Put decisions such as which step to run next or how many attempts remain in the machine and runner.
- **Bring code over in working pieces.** Start with the existing behavior of one workflow. Wrap or simplify its tools as you bring them over, and test the transitions that workflow uses. A tool can stay a standalone program until a machine needs to call it.

## Example for the layout discussion

The background-work handoff is the first example from the existing design. A node checks the status of a task. If it returns `running`, the machine records where to wait. If it returns `finished`, the successor gets the result. The test exercises those transitions across a handoff. That example is small enough to see whether the directory structure makes the whole workflow easy to find. [Existing NedsNodes draft, sections 3–5 and 10–12](https://github.com/nedsnodes/nedsnodes/pull/5404)
