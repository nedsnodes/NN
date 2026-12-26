Parent: [documentation\_\_AA](../documentation__AA.md) · Exports To: src/nn/PIA/prose\_info/docs/citations\_\_best\_practices.md · Owner: prose\_info\_manager · Status: #raw · #edit · #last\_edit: 2026-12-26T06:44Z · #last\_fast\_review: 2026-12-26T06:44Z · #last\_full\_review: 2026-12-26T06:44Z

Related: [NN\_glossary](../../glossaries/docs/NN_glossary.md) · [naming\_\_AA](../../naming__AA.md)

---

## 1. Purpose

An NN-citation points to the evidence behind a claim, ruling, finding or dependency, so that a human or agent can open or find it in one step: a click, or one grep. Rulings, root-cause reports, review findings, and the `#blocked_by` and `#blocking` tags all depend on citations.

## 2. Format

Write the item's title or name, and make it a clickable link when it can be opened. For a commit, PR or GHI, put that word in front. Never cite by a bare number, hash or ID alone: numbers mean almost nothing to a reader, while titles and links do. The link shows which repo an item is in. Where there is no link, name the repo if it isn't the one the text is about.

Where links don't work, as in a commit message or a PR title, write the title in quotation marks, with the number: PR 12 "TITLE". Leave "Fixes #123" as it is, because GitHub closes the issue by that number, and put the title after it.

| **Citation-type** | **Write it as** | **Example** |
| --- | --- | --- |
| commit | commit + short hash + subject line | commit b2caf54 "Tighten Git and GitHub multi-agent anti-collision rules in AGENTS.md" |
| definition | the term, linked to its glossary | `NN_cost` in [NN\_glossary](../../glossaries/docs/NN_glossary.md) |
| file | repo-relative path, plus the nearest section heading and a quoted phrase when citing inside it | src/nn/PIA/naming\_\_AA.md › 4. A name is good, plain English: "starts with its verb" |
| `GHI` | `GHI` + linked title | `GHI` \<linked issue title\> |
| Google Doc | linked doc title › section heading | [NN\_principles](../../../common/docs/NN_principles.md) › [NN\_principles](../../../common/docs/NN_principles.md) |
| PR | PR + linked title | PR \<linked PR title\> |
| session | the agent's name + session ID + line number in the session's transcript | pia\_manager, session SESSION\_ID, transcript line 1850 |
| skill | the skill name with its leading slash | /cold-read |
| tag | the tag as written | `#blocked_by` |
| user-ruling | who and when, the exact words, and where they were said, as a session or a linked doc | The user, 2026-12-07: "..." (nn-leader, session SESSION\_ID, transcript line 210) |

## 3. Citing a Spot Inside a File

Line numbers drift with every edit, so prefer the nearest section heading or anchor plus a short exact quote. That makes the spot trivial to find with grep, and the citation survives edits elsewhere in the file.

## 4. Open Questions

- Open question (#open-question): how to cite log entries (entry number or ID?), agent JSONL transcripts, and session-dialogs.
- Open question (#open-question): whether to add unique citation markers (for example a short GUID) to items that are cited often, when a heading plus a quote is not unique enough. Ideally every citation is easy to find, and markers can be added in most places if needed.

## 5. Bare-Citation Rewrite (Partly Built)

- What runs today: bare\_citation\_rewrite (src/nn/PIA/prose\_info/bare\_citation\_rewrite/), run by hand. It is code only. It reads text on stdin and prints JSON with the corrected text, in which each citation of a GitHub PR, GHI or commit has its title and link. It changes nothing on GitHub. It reports what it can't identify for certain, and leaves that text as it was. To run it: uv run python -m nn.PIA.prose\_info.bare\_citation\_rewrite --default-repo OWNER/REPO \< FILE. The default repo is the one that a bare "PR 12" belongs to; without it, such a citation is only reported. The tool also rewrites citations inside a quotation, so put the user's exact words back afterwards. The hooks, the prompt step and the Drive lookups below are planned. When finished, it checks any text an agent is about to publish (a PR title or body, a commit message, a GHI, a review finding, or a Google Docs edit) and fixes bare citations before a reader sees them. A chat reply isn't covered: no hook sees it before it is sent.
- Code, step 1 (detect): find candidate bare citations: #123, PR 123, `GHI` 123, issue 123, a 7- to 40-character hex string that looks like a commit hash, a bare Google Docs URL or Drive ID, and a link whose text is its own URL. Skip tags, $states, code blocks, quoted words, and anything already in the format in section 2, such as the hash in commit b2caf54 "Subject line".
- Code, step 2 (resolve): look each one up (gh for PR and `GHI` titles and URLs, git log for a commit's subject line, the Drive API for a doc's title) and rewrite it in the format in section 2. A number without a repo belongs to the repo that the text is for, if there is only one.
- Prompt, only when code can't decide: which repo a bare #123 belongs to, whether a hex string is really a commit, and whether a number is a citation at all ("3 docs" is not). What the prompt finds not to be a citation is passed on to step 3, which skips it.
- Code, step 3 (verify): run step 1 again on the rewritten text and report `$pass` (the text had no bare citations), $fixed (every bare citation was rewritten) or `$needs_human` (something it couldn't identify for certain, or a lookup that failed).
- Where it runs: in each CLI's pre-tool hook (Claude Code, Codex and agy), and as a CI check on PR titles, PR bodies and commit messages. On $fixed, the hook blocks the call and gives the agent the corrected text to send instead. Open questions (#open-question): on $needs\_human, does the hook block the text, or let it through with a warning? And does the CI check fail, or only comment? agy has no hook that runs before a chat reply is sent: its Stop hook fires afterwards and can only ask for a corrected follow-up. The hook's lookups use a short-lived local title cache and have 10 seconds in all. A citation that isn't looked up by then, or when offline, counts as $needs\_human, so slow lookups can't use up the hook's 30 seconds.
- Why build it: it's small, every agent needs it today (agents still slip into bare numbers), and it exercises the whole meta-tool pattern, including a `CPC` step (code, then a prompt, then code) that returns one schema-checked $state. Its tests come straight from real slips.

Reference (obsolete v1, for history only): ID-type in the [nedsnodes glossary](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-glossary.md)
