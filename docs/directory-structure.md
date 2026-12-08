# NN directory structure

Index: [NN Home](./README.md) · #suggest  
Owner: documentation-expertdocumentation-manager · Status: #aspirational · #last-fast-review: 2026-12-04 · #last-full-review: 2026-12-04  
---

The main checkout is at ~/NN.

## Inside the repo

Use standard src Python layout. [Python Packaging: src layout vs flat layout](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)

NN/  
  AGENTS.md  
  docs/  
    directory-structure.md  
  src/  
    nn/  
      \<system\>/  
        \<node\>/    # code, __prompt.md, __schema.json, and co-located __test.py  
  tests/           # reserved for tests that test multiple systems 

All non test code lives under, src/nn/, organized by system: src/nn/\<system\>/\<node\>/. Subsystems live in subdirectories under their higher level system or subsystem. Each node's tests sit beside its code as \<node\>__test.py; the top-level tests/ is reserved for tests that don't fit in one system. 

The expert that owns each system is listed in the roster:  [NN Agents Roster](./named-agents-roster.md). The worktree folders names correspond to these names, less their final agent type suffix. While remote control names can change we don’t plan to change their worktree folder names. Put the agent worktrees at ~/NN-worktrees/.

----

* How to add, rename, or retire a named agent: see [NN Named Agents Lifecycle](./named-agents-lifecycle.md).

---------

See [NN Named Agents Lifecycle](./named-agents-lifecycle.md) and [NN Agents Roster](./named-agents-roster.md). 

[NN Machine Setup (Mac & ned-box)](./machine-setup.md)

## Software Development as a State Machine

NN's goal is to formalize a software development state machine. Nodes are built from tools, custom code, AI prompts, MD files, logs, and CPC, which is a tight blend of code and prompts, and human user interactions. Nodes in NN should be designed to fit into the relevant NN state machines that formalize SDLC.

In NN's state machines, a node does one (simple or complex) job and reports a named result through a typed JSON interface. The machine's JSON definition says where each result leads.

When files are only used on a single node, they should all be contained in that node's directory. We group related nodes under a system or subsystem directory.Related nodes are grouped under a system or subsystem directory; where each file goes is defined under Directory names and file names below.

## Directory names and file names follow our [NN Naming Rules](./naming-rules.md).

* Files, code, prompts, and tests, for a single specific node sit under that node's directory, files for a group of nodes or subnodes, fit under that directory, and its individual nodes sit below it. Files for many high level systems sit in a common directory?Placement rule: put each file in the lowest directory that contains every node that uses it.  
* 1. Used by one node: the node's code, __prompt.md, __schema.json and __test.py sit together in that node's directory, src/nn/\<system\>/\<node\>/ (for example src/nn/code_review/pr_reviewer/pr_reviewer.py, pr_reviewer__prompt.md, pr_reviewer__schema.json, pr_reviewer__test.py). An agent loads one directory to see everything about the node, and its owner sees everything in one place.  
* 2. Shared by several nodes of one system or subsystem: the file sits in that system's (or subsystem's) directory, beside the node directories, and uses the __shared subtype (for example src/nn/code_review/review_loop__shared.py). A subsystem is a subdirectory of its system and follows the same rule.  
* 3. Shared by several top-level systems: the file sits in a common system, src/nn/common/\<node\>/. #open-question The name of that common system, and which named agent owns it.  
* 4. Tests follow the code: a node's tests sit beside it as \<module\>__test.py; only a test that spans several systems goes in the top-level tests/.  
* pytest runs with --import-mode=importlib, so co-located tests with the same base name in different directories don't collide, and nothing is added to sys.path.

## Gotchas

Agents should not run bare pytest or python src/my_pkg/foo.py, hitting ModuleNotFoundError, and "fixing" it by injecting sys.path.insert(...)
