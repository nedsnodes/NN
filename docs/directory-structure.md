# NN directory structure

Index: [NN Home](./README.md)

## The main checkout is at \~/NN.

NN uses long lived named agents. See NN-named-agents\_\_overview

The original remote control name of named agents sets their worktree folder name. While remote control names can change we don’t plan to change their worktree folder names. Put the agent worktrees at \~/NN-worktrees/.

\----

* How to Add a named agent and create its worktree  
* How to change a display name.  
* How to retire an agent, after saving its work and handoff.   
  * Use Git’s worktree operation to remove a checkout so Git updates its records.  
  * The old agent-seat model is a reference for what we already preserve. [https\://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-agent-seat-model.md](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-agent-seat-model.md)

\---------

Here is the list of long-lived agent names. These names are used both for Claude remote-control and their worktree name.  See [NN Long-Lived Agent Names (Roster)](./named-agents-roster.md).

\[what about \] [Existing NedsNodes machine setup](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-mac-and-ned-box-machine-setup.md) \[needs updating\]

## Inside the repo

Use standard source Python layout. [https\://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)

NN/  
  AGENTS.md  
  docs/  
    directory-structure.md  
  src/  
    pull\_requests/  
  tests/

\[please explain here what would be in a pull\_requests directory. Use concrete examples, real ones if you have them. Is this really needed or are we over designing? 

## Software Development as a State Machine

NN's goal is to formalize a software development state machine. Nodes are built from tools, custom code, AI prompts, MD files, logs, and CPC, a tight blend of code and prompts, and human user interactions, which could be CLI or web page based. Neds Nodes should be designed to fit into the relevant NN state machines that formalize SDLC.

In NN's state machines, a node does one job and reports a named result through a typed JSON interface. The machine's JSON definition says where each result leads.

When files are only used on a single node, they should all be contained in that node's directory. We group related nodes under a system or subsystem directory.

## Naming Rules

See [NN Naming Rules](./naming-rules.md).

Name Structures Rules

Use underscores between words in Python module and package names. 

* For a file with a distinct role, append \_\_\<role\> to its name before the extension.Prefix subtypes of Python, MD or other file types with double underscores.   
* Prefix named node output states with \$.  
* Use \# to prefix tags  \[i'd like a list of all tags we used in the old nedsnodes\]  
* Keep a node’s input prompt beside the node asIf a node needs a input\_prompt, keep it beside the node as \<node\_name\>\_\_prompt.md.

Need list of all python and MD file types and subtypes.

### AGY suggested this \- but I don't know if it's useful One key AGENTS.md tip for src layout

The main mistake agents make with src layout is running bare pytest or python src/my\_pkg/foo.py, hitting ModuleNotFoundError, and "fixing" it by injecting sys.path.insert(...) hacks. Prevent that upfront in your root AGENTS.md:

markdown

\#\# Commands

\- Install / sync deps: \`uv sync\`

\- Run tests: \`uv run pytest\`

\- Run app/module: \`uv run python \-m my\_pkg\`

\- Never run bare \`python src/...\` or modify \`sys.path\` in code or tests.  
