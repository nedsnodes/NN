Parent: [documentation\_\_AA](../documentation__AA.md) · Exports To: src/nn/PIA/prose\_info/docs/citations\_\_best\_practices.md · Owner: prose\_info\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T06:47Z · #last\_fast\_review: 2026-12-25T06:48Z · #last\_full\_review: pending

Related: [NN\_glossary](../../glossaries/docs/NN_glossary.md) · [tags\_\_glossary](../../naming/docs/tags__glossary.md) · [naming\_\_AA](../../naming/naming__AA.md)

---

## 1. Purpose

An NN-citation points to the evidence behind a claim, ruling, finding or dependency, so that a human or agent can open or find it in one step: a click, or one grep. Rulings, root-cause reports, review findings, and the #blocked\_by and #blocking tags all depend on citations.

## 2. Format

Write the citation-type, then the item's title or name, and make it a clickable link when it can be opened. Never cite by a bare number, hash or ID alone: numbers mean almost nothing to a reader, while titles and links do.

| **Citation-type** | **Write it as** | **Example** |
| --- | --- | --- |
| commit | commit + short hash + subject line | commit b2caf54 "Tighten Git and GitHub multi-agent anti-collision rules in AGENTS.md" |
| definition | the term, linked to its glossary | NN\_cost in [NN\_glossary](../../glossaries/docs/NN_glossary.md) |
| file | repo-relative path, plus the nearest section heading and a quoted phrase when citing inside it | src/nn/PIA/naming/naming\_\_AA.md › 4. A name is good, plain English: "starts with its verb" |
| GHI | GHI + linked title | GHI \<linked issue title\> |
| Google Doc | linked doc title › section heading | [NN\_principles](../../../common/docs/NN_principles.md) › NN\_principles |
| PR | PR + linked title | PR \<linked PR title\> |
| session | agent handle + session ID + turn, until session-snapshots exist | #open-question |
| skill | the skill name with its leading slash | /cold-read |
| tag | the tag as written | #blocked\_by |
| user-ruling | the user's exact words, date, and where they were said | The user in chat, 2026-12-07: "..." |

## 3. Citing a Spot Inside a File

Line numbers drift with every edit, so prefer the nearest section heading or anchor plus a short exact quote. That makes the spot trivial to find with grep, and the citation survives edits elsewhere in the file.

## 4. Open Questions

- Open question (#open-question): how to cite log entries (entry number or ID?), agent JSONL transcripts, and session-dialogs.
- Open question (#open-question): whether to add unique citation markers (for example a short GUID) to items that are cited often, when a heading plus a quote is not unique enough. Ideally every citation is easy to find, and markers can be added in most places if needed.

## 5. Bare-Citation Rewrite (#aspirational)

- What runs today: bare\_citation\_rewrite (src/nn/PIA/prose\_info/bare\_citation\_rewrite/), run by hand. It is code only and rewrites GitHub PRs, GHIs and commits. It reports what it can't identify for certain, and leaves that text as it was. The hooks, the prompt step and the Drive lookups below are planned. When finished, it checks any text an agent is about to publish (a chat reply, a PR title or body, a commit message, a GHI, a review finding, or a Google Docs edit) and fixes bare citations before a reader sees them.
- Code, step 1 (detect): find candidate bare citations: #123, PR 123, GHI 123, issue 123, a 7- to 40-character hex string that looks like a commit hash, a bare Google Docs URL or Drive ID, and a link whose text is its own URL. Skip tags, $states, code blocks, and anything already in the format in section 2, such as the hash in commit b2caf54 "Subject line".
- Code, step 2 (resolve): look each one up (gh for PR and GHI titles and URLs, git log for a commit's subject line, the Drive API for a doc's title) and rewrite it in the format in section 2.
- Prompt, only when code can't decide: which repo a bare #123 belongs to, whether a hex string is really a commit, and whether a number is a citation at all ("3 docs" is not).
- Code, step 3 (verify): run step 1 again on the rewritten text and report $pass (the text had no bare citations), $fixed (every bare citation was rewritten) or $needs\_human (something it couldn't identify for certain).
- Where it runs: in each CLI's pre-tool hook (Claude Code, Codex and agy), and as a CI check on PR titles, PR bodies and commit messages. On $fixed, the hook blocks the call and gives the agent the corrected text to send instead. On $needs\_human, open question (#open-question): block the text, or let it through with a warning. agy has no hook that runs before a chat reply is sent: its Stop hook fires afterwards and can only ask for a corrected follow-up. The hook's lookups use a short-lived local title cache and fall back to $needs\_human when offline, so a slow lookup never stalls the 30-second hook.
- Why build it: it's small, every agent needs it today (agents still slip into bare numbers), and it exercises the whole meta-tool pattern, including a CPC step (code, then a prompt, then code) that returns one schema-checked $state. Its tests come straight from real slips.

Reference (obsolete v1, for history only): ID-type in the [nedsnodes glossary](https://github.com/nedsnodes/nedsnodes/blob/main/docs/nedsnodes-wiki/nedsnodes-glossary.md)
