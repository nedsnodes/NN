Owner: docs_manager

Parent: [docs\_system\_\_AA](../docs_system__AA.md)

To use or change docs\_system, read: [NN\_glossary](../../glossaries/docs/NN_glossary.md)

To change how docs\_system itself works (its rules, code or tests), also read: citation\_check\_\_HLD (Drive only)

---

## 1. Purpose

An `NN_citation` points to the evidence behind a claim, decision, finding or dependency, so that a human or agent can find and check it in one step: a click, or one command. It names the source. When it is about what the source says, it also gives a short exact quote, which shows the spot and can be checked. Root-cause reports, review findings, and the `#blocked_by` and `#blocking` tags all depend on citations.

## 2. Format

Write the item's title or name, and make it a clickable link when it can be opened. For a commit, PR or `GHI`, put that word in front. Never cite by a bare number, hash or ID alone: numbers mean almost nothing to a reader, while titles and links do. The link shows which repo an item is in. To cite one comment or review of a PR or `GHI`, link the title to that comment or review. Where there is no link, name the repo if it isn't the one the text is about.

Where links don't work, as in a commit message or a PR title, write the title in quotation marks, with the number: PR 12 "TITLE". Leave "Fixes #123" as it is, because GitHub closes the issue by that number, and put the title after it.

The table shows how to name each kind of source. When the citation is about what the source says, add the heading above the quote, if there is one, and the quote, in this order: SOURCE › HEADING: "QUOTE" (section 3).

| **Citation-type** | **Write it as** | **Example** |
| --- | --- | --- |
| commit | commit + short hash + subject line | commit b2caf54 "Tighten Git and GitHub multi-agent anti-collision rules in AGENTS.md" |
| definition | the term, linked to its glossary | `NN_cost` in [NN\_glossary](../../glossaries/docs/NN_glossary.md) |
| file | repo-relative path | src/nn/pinfo/naming\_\_AA.md › 4. A name is good, plain English: "starts with its verb" |
| `GHI` | `GHI` + linked title | `GHI` \<linked issue title\> |
| Google Doc | linked doc title | [NN\_principles](../../../common/docs/NN_principles.md) › 5. Keep designs, code and prose modular and syntactically simple, and pruned: "Clean up right away, as part of the work that made the mess" |
| PR | PR + linked title | PR \<linked PR title\> |
| session | the agent's name + session ID | pinfo\_manager, session SESSION\_ID: "QUOTE" |
| skill | the skill name with its leading slash | /cold-read |
| tag | the tag as written | `#blocked_by` |
| user-answer, in a message or a pull request, never in a doc | who and when, the exact words, and where they were said, as a session or a linked doc | The user, 2026-12-07: "..." (nn-leader, session SESSION\_ID) |

## 3. Citing What a Source Says

This holds for every kind of source. Give the heading above the quote, if there is one, and a short exact quote. Leave out line numbers, because they change with every edit. If the version of a file matters, add the commit after the path, in the form of the table's first row: PATH, commit b2caf54 "SUBJECT LINE".

Before you write a citation with a quote, or rely on someone else's, check it with citation\_check: uv run --project \~/NN python -m nn.pinfo.docs\_system.citation\_check SOURCE --quote "TEXT". SOURCE is a file path, a link to a Google Doc, a GitHub link (to a PR, a `GHI`, a commit, or one comment or review), a session ID, or an agent's name for all its sessions. Add --commit HASH for a file as it was at a commit, --only\_user for only what the user wrote in a session, or --since DATE to leave out older messages. If TEXT has a $ or a backtick, put it in single quotes, or the shell changes it. If it has an apostrophe as well, write it to a file and give --quote - \< FILE. It can't read web pages or a PR's changed files, so check a quote from those yourself. Exit 0: the source has the words, and the output shows where, with the text around them. Exit 1: it doesn't have them, so read the source. Correct the quote if the source still supports the claim; if it doesn't, don't rely on the citation, and tell the owner of the text that has the citation. Exit 2: the tool couldn't tell, so look yourself. A yes proves only that the words are there, so read the text around them. The quote must be whole words, and stand inside one file, one tab of a doc, or one message, comment, title or description. The tool searches a session's messages, but not the agent's thinking or its tool calls, and a doc's text, comments and replies, but not its footnotes. It doesn't count words that a pending suggestion would add. If the quote stands in several spots, use a longer one, or say which spot you mean.

## 4. Open Questions

- Open question (#open-question): how to cite log entries (entry number or ID?).
