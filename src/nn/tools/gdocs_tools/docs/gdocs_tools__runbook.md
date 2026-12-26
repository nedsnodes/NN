Parent: [tools\_\_AA](../../tools__AA.md) · Exports To: src/nn/tools/gdocs\_tools/docs/gdocs\_tools\_\_runbook.md · Owner: tools\_manager · Status: #raw · #suggest · #last\_edit: 2026-12-25T04:47Z · #last\_fast\_review: 2026-12-25T04:47Z · #last\_full\_review: 2026-12-25T04:47Z

Related: [coordination\_\_AA](../../../agent_systems/coordination/coordination__AA.md) · [prose\_review\_\_AA](../../../PIA/prose_review/prose_review__AA.md) · [prose\_code\_data\_\_HLD](../../../PIA/prose_info/docs/prose_code_data__HLD.md) · [setup\_\_AA](../../../operations/setup/setup__AA.md) · [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md) · [nn-gdocs](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs)

---

How to work in NN's Google Docs: the steps and rules for agents

For an ordinary edit, suggestion or comment, read sections 1, 2 and 4 and the gotchas. Read the rest before you create, trash or export a doc, ask the user to review one, or change a header, list, table or layout. Claude agents on ned-box have no gdocs\_ MCP tools: they run the command nn-gdocs. Where this page names a tool, the command has the same name without gdocs\_ and with hyphens, so gdocs\_edit\_replace is nn-gdocs edit-replace. Two differ: gdocs\_overwrite\_body\_below\_rule is edit-replace-all, and gdocs\_whoami is auth whoami. A plain nn-gdocs read already gives the open comments and suggestion threads; add --include-closed for the closed ones.

## 1. Edit Mode: #edit or #suggest

`#edit` (the default) means agents may edit, suggest or comment. `#suggest` means agents may only suggest or comment, except in the header lines (Parent, Owner, Exports To, Status and Related, with their tags), which agents edit directly on every page. Only the user changes the `#edit` or `#suggest` tag.

The nn-gdocs edit tools follow the tag for you. On a `#suggest` page they edit a header line directly and turn any other edit into a suggestion. gdocs\_overwrite\_body\_below\_rule and gdocs\_format\_tables can't make suggestions, so they refuse. If the user approved a direct edit on a `#suggest` page, pass mode="edit" (CLI: --mode edit) to the tool you use, including those two. A `#suggest` tag in a doc's first tab covers all its tabs.

Never ask the user whether you may suggest or comment: they can say no when they read it. On a `#suggest` page, prefer a suggestion to a comment, because the user finds the text easier to read than the sidebar. Put proposed wording in a suggestion, never in a comment, and don't repeat a suggestion in a comment.

Read a passage just before you change it. The edit tools find text by matching it exactly, so if someone has changed the text you are replacing, the edit is refused, unless the same words also appear elsewhere in the doc: then that other copy is changed. To prevent that, match a phrase that appears only once. Read the passage again and redo your edit on the new text.

For more than one change to a doc, send one change list with gdocs\_change\_list\_apply (CLI: nn-gdocs change-list-apply DOC --changes FILE). It refuses only the changes it can't place safely and gives the reason for each, so fix and resend those. It also checks that the new text is in the doc, and returns each edited paragraph. It doesn't check comments, replies or link addresses, so read those back yourself. If a change comes back as unverified, read that passage, and resend the change if it's missing. The tool's description and the command's --help give the format of a change list.

Never use gdocs\_overwrite\_body\_below\_rule (until 2026-12-25 it was called gdocs\_replace\_all) on a doc that people edit, because it overwrites the whole page. On 2026-12-08 it wiped out answers the user had just typed.

Two working docs have their own rules. On the NN AGY-Claude Scratchpad (Drive only), add entries with gdocs\_entry\_post and never change older ones. Only nn-leader edits user\_tasks\_\_list (Drive only): send it your items, as [user\_tasks\_\_runbook](../../../user_experience/docs/user_tasks__runbook.md) says.

| **Page Type** | **How Agents Edit It** |
| --- | --- |
| **`#suggest` docs** | *Header lines: edit directly. Everything else: make a suggestion (gdocs\_suggest\_\*), or a comment (gdocs\_comment) if you have no wording to propose.* |
| *`#edit` docs (the default)* | *Edit directly (gdocs\_edit\_\*). Make a suggestion only when the user should decide on the wording. Ask any other question in a comment on the passage.* |

## 2. Clean Clickable Links Only (Never Raw URLs)

- Every link to an NN doc or web page shows a readable name to click, normally the page's title (for example, [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md)). Never show a bare URL, or a URL in parentheses after the title.
- Exception: a command, such as git clone https://github.com/nedsnodes/NN.git, keeps its raw URL so that readers can copy it. You can link to a Drive-only doc (one with no Exports To in its header) from any doc: the export to Git turns that link into plain text. In the master of a skill or prompt, put hyperlinks only in the header, above the horizontal line: plain\_text\_masters\_export refuses a master with a hyperlink below it.
- Native inline link support ([nn-gdocs](https://github.com/nedsnodes/NN/tree/main/src/nn/tools/gdocs_tools/nn_gdocs)): gdocs\_edit\_replace, gdocs\_suggest\_replace, gdocs\_edit\_insert, gdocs\_suggest\_insert, and gdocs\_edit\_append all natively parse inline \`\[Page Title\](url)\` Markdown links into clickable Google Docs hyperlinks in both EDIT and SUGGEST modes. Use gdocs\_edit\_link to turn an existing plain-text page title into a clickable link without changing its wording. (Inside comments/replies, including a reference URL when pointing to a target doc is fine.)

## 3. Page Header & Layout Standards

- Header: line 1 is Parent: LINK · Exports To: PATH IN GIT (left out on a Drive-only doc) · Owner: AGENT · Status: `#live`, `#aspirational`, `#raw` or `#placeholder` · `#edit` or `#suggest` · `#last_edit`: TIME · `#last_fast_review`: TIME · `#last_full_review`: TIME. Line 2 is Related: and its links. The owner is an agent's name from the [agents roster](../../../agent_systems/named_agents/agents_roster.md), such as prose\_info\_manager, not the account it writes with. Each TIME is in UTC, to the minute, such as 2026-12-24T15:36Z; a review that hasn't happened is pending, and an older plain date stays until its next update. If the header also has `#last_user_approval`, keep it. nn-gdocs updates `#last_edit` when an agent edits the text below the header. [documentation\_\_AA](../../../PIA/prose_info/documentation__AA.md) §5 has the full rules.
- Title: below the header, open the page with a title in normal words that also says what kind of page it is, such as "How to park a named agent: the steps".
- Status: give a new page `#raw`, or `#placeholder` if it only says what the page should become. Only the user's approval makes a page `#aspirational` or `#live`. If a page's status is wrong, its owner corrects it; if that isn't you, tell the owner.
- Layout: nn-gdocs create makes a new doc Pageless, with tables at most 468 PT wide (US Letter paper less two 1-inch margins), or up to 648 PT if a table would otherwise split words. After you add or edit a table on an `#edit` page, run nn-gdocs format-tables DOC (add --dry-run to preview). On a `#suggest` page, change the layout only when the user asks, and then pass --mode edit. Never change the layout of the manifesto, [What is NedsNodes (NN)](../../../../../README.md).
- **Table sorting:** Sort **lookup tables** alphabetically (A–Z) by the first column. Keep **ordered / procedural tables** (such as step-by-step commands) in workflow order.
- Lists: make every list a real bulleted or numbered list. nn-gdocs turns a line that starts with a hyphen and a space into a real bullet, but it leaves numbered items, nested items and lists in table cells as typed text. To make one of those a real list, use a small script, as the last gotcha says, with the request createParagraphBullets.

## 4. Identity, Suggestion & Privacy Hygiene

- Check your account first: before your first change in a session, run gdocs\_whoami (CLI: nn-gdocs --account NAME auth status) and confirm that it names your own agent account (agy, claude or codex), never the user's. If it doesn't, change nothing and tell whoever gave you the task. Every other CLI command needs --account NAME too, unless NN\_GDOCS\_ACCOUNT is set. [setup\_\_aa](../../../operations/setup/setup__AA.md) §3 covers setting up the MCP server and the CLI.
- Plain-text anchors vs. inline links: Anchor strings (find / quote / after) match plain visible document text — never pass Markdown styling (\*\*bold\*\*, heading # prefixes; literal # inside tags like `#live` is visible text), never use short ambiguous strings (like bare ?), and never span table cells or pending suggestion markers (\[+SUGGESTED\_INS:...\] / \[-SUGGESTED\_DEL:...\]). Replacement and inserted text accept plain text plus inline \`\[Page Title\](url)\` links.
- Name the suggestion in a Suggested reply: when you start a reply to the user with Suggested, include the exact ID of each suggestion from gdocs\_read, such as Suggested: suggest.abc123. comment\_thread\_sweep, the tool that resolves settled threads, uses it to check that the user accepted the suggestion.
- Withdraw your own bad suggestions, instead of leaving them for the user to reject. Get the suggestion's ID from gdocs\_read with include\_suggestions, then remove it with gdocs\_delete\_suggestion. gdocs\_reject\_suggestion can also remove another agent's suggestion: use it only if that agent agrees. Neither tool removes the user's. Never put a suggestion on text that already has a pending one: withdraw the old one if it's yours, or ask the agent that made it. If it's the user's, leave it and comment on nearby text.
- **Public-repo privacy:** Never put personal email addresses, local host paths (`/Users/...`, `/Volumes/...`), or secrets in a doc that is exported to Git. A Google Doc's ID isn't private, as long as the doc isn't shared by link.
- Hyperlink preservation on replace: gdocs\_edit\_replace and gdocs\_suggest\_replace preserve a uniform existing link (external URL or internal heading/bookmark) by default (preserve\_link=True; pass preserve\_link=False / --no-preserve-link to clear it, or supply inline \`\[Title\](url)\` links to override it). If only part of the old text was linked, write the links into the new text yourself.
- Pace your writes: stay under about 60 write calls per minute per account (the Docs API per-user write quota). Put related changes in one change list.
- Check before you report: a change list checks its own changes. After single edit calls, read each changed page once and confirm that every change is there before you say it's done.
- Reply to the user's comments: read every open thread to its last reply, with gdocs\_read (include\_comments and include\_suggestions), because a reply to a suggestion appears only in suggestion\_threads. Reply with gdocs\_reply on every thread you act on, and start with one of these words:
- Done: you made the change.
- Suggested: your suggestion is waiting for the user to accept it.
- Question: the user needs to decide.
- Deferred: give the reason, and link the agent\_tasks\_\_list (Drive only) row or GitHub issue that tracks the work. Create it before you reply.
- Leave the user's threads open: nn-gdocs refuses to resolve them. Only the user does, or comment\_thread\_sweep, which the user approved. It resolves a thread when your last reply starts with Done or Suggested, the user hasn't written there since, and every suggestion that you have named there since the user's last message is accepted. It waits until 48 hours after your last reply or the last of those acceptances, whichever is later.

## 5. Cold-Read Before Asking the User to Review

- Before you ask the user to review a page, give its current draft, with your pending suggestions included, the cold read its subtype needs: fast, full or none. The subtype is the ending of the page's name, such as `__runbook`. [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md) says which read each subtype needs; a page with no subtype gets a fast one. [prose\_review\_\_AA](../../../PIA/prose_review/prose_review__AA.md) has the steps. Fix what the readers got right, then update the review times in the header, directly on any page: `#last_fast_review` after a fast read, and both review times after a full one. The page is then ready for the user, even while your suggestions are pending.

## 6. Maintaining the Pseudo-Wiki (Navigation Graph, Anti-Dup & Cleanup)

- Every doc that is exported to Git must be reachable by links from [NN\_\_AA](../../../../../NN__AA.md), and its Parent link goes to the page above it. [documentation\_\_AA](../../../PIA/prose_info/documentation__AA.md) §3 has the full rules.
- Working docs (such as the scratchpad, handoff docs and other temporary docs) stay in Drive.
- To trash a doc, use nn-gdocs trash DOC (MCP: gdocs\_trash). It refuses unless your account created the doc and is the only one that has edited it. Inside the NN folder it also refuses unless the title starts with "NN Test —" or "\[EXP COPY\]", so give each throwaway doc one of those titles when you create it. If it refuses because the doc is a real NN doc that nobody needs any more, first make sure that what is still useful in it is where it belongs, then add --junk "REASON" --expect-title "TITLE" to the command. That needs no yes from the user. --junk refuses a doc that other NN docs link to, that has an unanswered comment or a pending suggestion, or that a person edited or posted on in the last 7 days: fix what its reasons name. If --junk refuses too and the doc should still go, that needs the user's yes: send the request to nn-leader for user\_tasks\_\_list (Drive only). After a yes, add --approved-by-user "THE USER'S WORDS" --expect-title "TITLE" to the command. If it still refuses, the user has to trash the doc.
- Related links go both ways between closely related docs, such as [naming\_\_AA](../../../PIA/naming__AA.md) and [directory\_structure\_\_AA](../../../PIA/directory_structure/directory_structure__AA.md). A page that many docs use, such as [NN\_glossary](../../../PIA/glossaries/docs/NN_glossary.md), doesn't list them all.
- Before you create a doc, look for an existing one in [NN\_\_AA](../../../../../NN__AA.md) and gdocs\_list\_folder. Before you write a script or command, search nedsnodes/NN and the older nedsnodes/nedsnodes. Extend what exists instead of duplicating it.
- Only prose\_info\_manager exports docs to Git and opens the pull request; to have a doc added, or exported soon, message it. It works on a branch in its own worktree, never in \~/NN, and runs: uv run python -m nn.PIA.prose\_info.docs\_export --export --repo-root .
- It exports every doc listed in \~/.config/nedsnodes/docs-export.json on ned-box (add a new doc there), rewrites the links between them, and runs the export gate. The gate fails on broken links, leftover Google Drive links, email addresses and local paths; to run it alone, use --verify-gate instead of --export. The export includes pending suggestions as if the user had accepted them. It skips AGENTS.md; [documentation\_\_AA](../../../PIA/prose_info/documentation__AA.md) §10 says how to export that file. If the gate fails (exit 1), fix the Google Doc, not the exported file, and export again.

## Gotchas

- No API request inserts a horizontal line. Creating a doc from Markdown (gdocs\_create) turns a --- line into one; on an existing doc, ask the user to add it, or have a browser-driving agent do it ([NN Browser Use\_\_runbook](../../browser_use/docs/browser_use__runbook.md)).
- Creating a doc from Markdown silently drops text in angle brackets, such as \<agent\>/\<task\>. After creating a doc, check every placeholder and restore any that are missing with a plain-text edit. It also reads a pair of asterisks as italics and drops them, so mcp(\*) and tool(\*) on one line become mcp() and tool(). Write each as \\\*, or put the term in backticks.
- Adjacent suggestions from the same account merge into one, so the user must accept or reject them together. Leave unchanged text between changes the user should judge separately.
- A comment can't be anchored on text inside a pending suggested deletion. Anchor it on nearby text.
- Text inserted inside or next to a link can pick up the link, so check the links after such an insert. To clear one, replace the text with preserve\_link=false.
- Deleting the newline just before a table fails with HTTP 400. Delete the paragraph's text and leave its newline.
- nn-gdocs can add a table row (table\_row\_insert in a change list), but it can't delete a row or a table. For that, use a small Python script that calls batch\_update on nn\_gdocs's GoogleDocsClient(account=NAME), so that it writes as your own account. In the request's writeControl, set requiredRevisionId to the revision you just read, and on a `#suggest` page set writeMode to SUGGEST. Then read the doc to check the result.
