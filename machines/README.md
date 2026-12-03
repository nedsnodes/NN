# Machine layout and naming

Give each workflow one directory. Keep its machine definition, workflow-specific nodes, prompts, and tests together. The paths below illustrate where the background-work handoff workflow would go.

```text
machines/
  background-work-handoff/
    machine.json
    nodes/
      check_background_task.py
    tests/
      test_background_work_handoff.py
      test_check_background_task.py
nodes/    # Shared nodes, when a second machine needs them
runner/   # Code that runs and resumes machines
```

| Item | Convention | Example |
| --- | --- | --- |
| Machine and step IDs | Lowercase words joined by hyphens. The machine ID matches its directory. Name a step for the work it does. | `background-work-handoff`, `check-background-task` |
| Output states | Name the result in lowercase, using hyphens between words. | `running`, `finished`, `could-not-run` |
| Python and tests | Use `snake_case` and the `test_` prefix for tests. | `check_background_task.py`, `test_check_background_task.py` |
| Node prompts | Put the prompt beside the implementation with the same stem and a `.prompt.md` suffix. | `review_change.py`, `review_change.prompt.md` |

## Formalize as each workflow moves

- **A machine owns the order.** Its `machine.json` declares the starting step, the steps it can run, and where each output state leads. The runner records where a machine is waiting so it can resume when an event or a person's answer arrives.
- **A node owns one job.** Give it typed inputs and outputs. Its `output_state` names one result from a fixed list. Record any side effects and whether the job can safely run again after interruption. A node can be tested directly. It does its job and returns its result to the runner.
- **Keep prompts at the point of judgment.** Add a prompt beside the node that uses it. Put decisions such as which step to run next or how many attempts remain in the machine and runner.
- **Bring code over in working pieces.** Start with the existing behavior of one workflow. Wrap or simplify its tools as you bring them over, and test the transitions that workflow uses. Keep reusable tools callable on their own. Move a node into the shared directory when another machine needs the same job.
