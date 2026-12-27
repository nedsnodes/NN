Parent: [docs\_system\_\_AA](../docs_system__AA.md) · Exports To: src/nn/pinfo/docs\_system/docs/citations\_\_best\_practices.md · Owner: docs\_manager · Status: #raw · #edit · #last\_edit: 2026-12-27T13:03Z · #last\_fast\_review: 2026-12-27T13:03Z · #last\_full\_review: 2026-12-26T06:44Z

Related: [NN\_glossary](../../glossaries/docs/NN_glossary.md) · [naming\_\_AA](../../naming__AA.md) · citation\_check\_\_HLD (Drive only)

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
| Google Doc | linked doc title | [NN\_principles](../../../common/docs/NN_principles.md) › 5. Keep everything minimal, simple and said once: "Clean up as part of the work that made the mess" |
| PR | PR + linked title | PR \<linked PR title\> |
| session | the agent's name + session ID | pinfo\_manager, session SESSION\_ID: "QUOTE" |
| skill | the skill name with its leading slash | /cold-read |
| tag | the tag as written | `#blocked_by` |
| user-answer, in a message or a pull request, never in a doc | who and when, the exact words, and where they were said, as a session or a linked doc | The user, 2026-12-07: "..." (nn-leader, session SESSION\_ID) |

## 3. Citing What a Source Says

This holds for every kind of source. Give the heading above the quote, if there is one, and a short exact quote. Leave out line numbers, because they change with every edit. If the version of a file matters, add the commit after the path, in the form of the table's first row: PATH, commit b2caf54 "SUBJECT LINE".

Before you write a citation with a quote, or rely on someone else's, check it with citation\_check: uv run --project \~/NN python -m nn.pinfo.docs\_system.citation\_check SOURCE --quote "TEXT". SOURCE is a file path, a link to a Google Doc, a GitHub link (to a PR, a `GHI`, a commit, or one comment or review), a session ID, or an agent's name for all its sessions. Add --commit HASH for a file as it was at a commit, --only\_user for only what the user wrote in a session, or --since DATE to leave out older messages. If TEXT has a $ or a backtick, put it in single quotes, or the shell changes it. If it has an apostrophe as well, write it to a file and give --quote - \< FILE. It can't read web pages or a PR's changed files, so check a quote from those yourself. Exit 0: the source has the words, and the output shows where, with the text around them. Exit 1: it doesn't have them, so read the source. Correct the quote if the source still supports the claim; if it doesn't, don't rely on the citation, and tell the owner of the text that has the citation. Exit 2: the tool couldn't tell, so look yourself. A yes proves only that the words are there, so read the text around them.

## 4. Open Questions

- Open question (#open-question): how to cite log entries (entry number or ID?).

## 5. Bare-Citation Rewrite (Partly Built)

- What runs today: bare\_citation\_rewrite (src/nn/pinfo/docs\_system/bare\_citation\_rewrite/), run by hand. It is code only. It reads text on stdin and prints JSON with the corrected text, in which each citation of a GitHub PR, `GHI` or commit has its title and link. It changes nothing on GitHub. It reports what it can't identify for certain, and leaves that text as it was. To run it: uv run --project \~/NN python -m nn.pinfo.docs\_system.bare\_citation\_rewrite --default-repo OWNER/REPO \< FILE. The default repo is the one that a bare "PR 12" belongs to; without it, such a citation is only reported. The tool also rewrites citations inside a quotation, so put the exact words of every quotation back afterwards. It doesn't know the form PR 12 "TITLE" yet, and would add a link to it, so don't run it on commit messages or PR titles. The hooks, the CI check, the prompt step, the Drive lookups and the skipping of quoted words below are planned. When finished, it checks any text an agent is about to publish (a PR title or body, a commit message, a `GHI`, a review finding, or a Google Docs edit) and fixes bare citations before a reader sees them. A chat reply isn't covered: no hook sees it before it is sent.
- Code, step 1 (detect): find candidate bare citations: #123, PR 123, `GHI` 123, issue 123, a 7- to 40-character hex string that looks like a commit hash, a bare Google Docs URL or Drive ID, and a link whose text is its own URL. Skip tags, $states, code blocks, quoted words, and anything already in the format in section 2, such as the hash in commit b2caf54 "Subject line".
- Code, step 2 (resolve): look each one up (gh for PR and `GHI` titles and URLs, git log for a commit's subject line, the Drive API for a doc's title) and rewrite it in the format in section 2. A number without a repo belongs to the repo that the text is for, if there is only one.
- Prompt, only when code can't decide: which repo a bare #123 belongs to, whether a hex string is really a commit, and whether a number is a citation at all ("3 docs" is not). What the prompt finds not to be a citation is passed on to step 3, which skips it.
- Code, step 3 (verify): run step 1 again on the rewritten text and report `$pass` (the text had no bare citations), $fixed (every bare citation was rewritten) or `$needs_human` (something it couldn't identify for certain, or a lookup that failed).
- Where it runs: in each CLI's pre-tool hook (Claude Code, Codex and agy), and as a CI check on PR titles, PR bodies and commit messages. On $fixed, the hook blocks the call and gives the agent the corrected text to send instead. Open questions (#open-question): on `$needs_human`, does the hook block the text, or let it through with a warning? And does the CI check fail, or only comment? agy has no hook that runs before a chat reply is sent: its Stop hook fires afterwards and can only ask for a corrected follow-up. The hook's lookups use a short-lived local title cache and have 10 seconds in all. A citation that isn't looked up by then, or when offline, counts as `$needs_human`, so slow lookups can't use up the hook's 30 seconds.
- Why build it: it's small, every agent needs it today (agents still slip into bare numbers), and it exercises the whole meta-tool pattern, including a `CPC` step (code, then a prompt, then code) that returns one schema-checked $state. Its tests come straight from real slips.
