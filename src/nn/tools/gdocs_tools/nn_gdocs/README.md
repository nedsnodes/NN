# nn-gdocs

Shared Python **CLI + MCP server** for Google Docs collaboration across **Antigravity**, **Claude Code**, and **Codex**, built directly on Google Docs API v1 and Google Drive API v3:

- **Native Suggested Edits** (`writeControl.writeMode = "SUGGEST"`)
- **Inline text-anchored comments** (`insertComment` with exact UTF-16 ranges & concurrency checks)
- **Comment & suggestion thread replies / resolution** (`addCommentReply` with `commentId` or `suggestionId`)
- **Direct edits, clickable hyperlinks & Markdown doc creation** (`writeMode = "EDIT"`, Drive v3 `text/markdown` upload in one multipart request, which Google limits to 5 MB)
- **Markdown export** (`gdocs_export_md` / `nn-gdocs export` via the Docs API; without pending suggestions, unless you ask for them)
- **Per-agent Gmail identities** (each agent pins its own `NN_GDOCS_ACCOUNT` in its MCP config)

---

## 1. One-Time Google Cloud Setup (Long-Lived Tokens, \$0)

> **Why per-agent Gmail OAuth instead of Service Accounts?** Google Cloud Service Accounts display raw `...@<project>.iam.gserviceaccount.com` robot identities on Google Docs comments and Suggested Edits. Using dedicated free Gmail accounts gives each agent a clean display name and avatar at \$0 cost.

1. Create (or select) a Google Cloud project in [Google Cloud Console](https://console.cloud.google.com/).
2. Enable both **Google Docs API** and **Google Drive API**.
3. Configure **Google Auth Platform → Branding**:
   - Fill in **App name**, **User support email**, **Application home page**, **Application privacy policy link**, and **Authorized domains**.
   - Leave **App logo** empty (uploading a logo triggers Google verification).
4. Under **Google Auth Platform → Audience**, choose **External** and click **Publish app** to switch from *Testing* to **In production** (do **not** submit for Google verification):
   - **Why:** External apps left in *Testing* forcibly expire OAuth refresh tokens after **7 days**. Switching to **In production (unverified)** is free (\$0), supports up to 100 users, and makes newly minted refresh tokens **long-lived** (valid indefinitely unless unused for 6 months, revoked, or exceeding Google's 100-token per-client limit).
   - **Important:** Any token minted *before* clicking **Publish app** still expires after 7 days—re-run `nn-gdocs auth login <agent>` once per agent after publishing (click **Advanced → Go to \<App Name\> (unsafe) → Continue** on the unverified interstitial).
5. Under **Google Auth Platform → Clients**, create a **Desktop app** OAuth 2.0 client, download its JSON, and save it with private permissions:
   ```bash
   mkdir -p -m 700 ~/.config/nn-gdocs
   mv ~/Downloads/client_secret_*.json ~/.config/nn-gdocs/client_secret.json
   chmod 600 ~/.config/nn-gdocs/client_secret.json
   ```
6. Create a shared Google Drive folder for your docs and share it with each agent's Gmail as **Editor** (or **Commenter** if you want Google Drive itself to prevent direct edits; note that Google omits `revisionId` on `documents.get` for Commenter-only accounts, so their anchored comments cannot use `requiredRevisionId` optimistic locking against concurrent edits).

---

## 2. Install & Authenticate Each Agent Once

If your NN checkout sits on a shared network volume (e.g., SMB between macOS and Linux), keep the Python virtualenv on local disk via `UV_PROJECT_ENVIRONMENT` so OS-specific wheels never collide and MCP startup stays instant:

```bash
cd ~/NN/src/nn/tools/gdocs_tools/nn_gdocs
export UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv"
uv sync

# Sign in each agent's Gmail once (choose the matching Gmail account in the browser):
"$UV_PROJECT_ENVIRONMENT/bin/nn-gdocs" auth login agy
"$UV_PROJECT_ENVIRONMENT/bin/nn-gdocs" auth login claude
"$UV_PROJECT_ENVIRONMENT/bin/nn-gdocs" auth login codex

# Verify all tokens refresh cleanly and authenticate:
"$UV_PROJECT_ENVIRONMENT/bin/nn-gdocs" auth status
```

### After Pulling a Change That Renames Modules or Entry Points

The installed `nn-gdocs` and `nn-gdocs-mcp` commands are small scripts that import a fixed module path. After pulling a change that renames modules, both fail with `ModuleNotFoundError` until the package is reinstalled. Running MCP servers keep working until they restart, so the failure can show up later and look unrelated. On every machine with a venv:

```bash
cd ~/NN/src/nn/tools/gdocs_tools/nn_gdocs
UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv" uv sync --reinstall-package nn-gdocs
"$HOME/.local/share/nn-gdocs-venv/bin/nn-gdocs" auth status
```

Then restart each agent's nn-gdocs MCP server (or the agent session) and confirm `gdocs_whoami` works.

### Headless Linux Server Setup (No Browser Needed)
OAuth token JSON files are OS-independent. On a headless Linux server:
1. From `~/NN/src/nn/tools/gdocs_tools/nn_gdocs` (in `~/NN` itself, `uv sync` would install `nn` in place of `nn-gdocs`), create a local Linux virtualenv using `UV_PROJECT_ENVIRONMENT="$HOME/.local/share/nn-gdocs-venv" uv sync`.
2. Either:
   - **One-time copy from desktop:** Copy `~/.config/nn-gdocs/` to the server and enforce `chmod 700 ~/.config/nn-gdocs ~/.config/nn-gdocs/tokens` and `chmod 600 ~/.config/nn-gdocs/client_secret.json ~/.config/nn-gdocs/tokens/*.json`.
   - **Shared config store:** Place `client_secret.json` and `tokens/` in a private, non-git directory (`0700` dirs / `0600` files) accessible to both machines, and set `NN_GDOCS_CONFIG_DIR` in your shell **and** in each agent's MCP `env` block below. Token refreshes write atomically with per-account locking.
   - **Trust boundary note:** Any process that can read a shared `NN_GDOCS_CONFIG_DIR` can access every agent token stored in it. If you want strict OS-level separation between agents, give each agent its own `NN_GDOCS_CONFIG_DIR`.

---

## 3. Wire Into Antigravity, Claude Code, and Codex

Each agent runs the same local MCP server binary, locked to its own Gmail identity via `NN_GDOCS_ACCOUNT` (and defaulting folder listing to `NN_GDOCS_DEFAULT_FOLDER`; without that variable, the command and the server use `folder_id` in `~/.config/nn-agents/nn-agents.json`, and the variable set to nothing means no folder). Optional env vars:
- `NN_GDOCS_CONFIG_DIR`: custom config/token directory (default `~/.config/nn-gdocs`).
- `NN_GDOCS_EXPORT_DIR`: enables writing exported Markdown files over MCP strictly inside this directory (when unset, `gdocs_export_md` returns Markdown inline only).

### Antigravity (`~/.gemini/config/mcp_config.json`)
```json
{
  "mcpServers": {
    "nn-gdocs": {
      "command": "/path/to/nn-gdocs-venv/bin/nn-gdocs-mcp",
      "env": {
        "NN_GDOCS_ACCOUNT": "agy",
        "NN_GDOCS_DEFAULT_FOLDER": "<YOUR_SHARED_FOLDER_ID>"
      }
    }
  }
}
```

### Claude Code (user scope)
```bash
claude mcp add -s user nn-gdocs \
  -e NN_GDOCS_ACCOUNT=claude \
  -e NN_GDOCS_DEFAULT_FOLDER=<YOUR_SHARED_FOLDER_ID> \
  -- /path/to/nn-gdocs-venv/bin/nn-gdocs-mcp
```

### Codex (`~/.codex/config.toml`)
```toml
[mcp_servers.nn-gdocs]
command = "/path/to/nn-gdocs-venv/bin/nn-gdocs-mcp"
args = []
enabled = true

[mcp_servers.nn-gdocs.env]
NN_GDOCS_ACCOUNT = "codex"
NN_GDOCS_DEFAULT_FOLDER = "<YOUR_SHARED_FOLDER_ID>"

# Required for headless `codex exec` (`approval = "never"`). Approve the tools
# that read, comment, suggest, and make direct edits. On a `#suggest` doc those
# edit tools make suggestions by default, but still edit header lines directly,
# and anything with mode="edit", which is only for `PAC`. If `NN_AGENT_NAME` is
# set, a suggestion or a question also notes that agent in the doc's Drive
# properties.
# Overwriting a whole body, and accepting, rejecting or deleting suggestions
# aren't approved:
[mcp_servers.nn-gdocs.tools.gdocs_whoami]
approval_mode = "approve"
[mcp_servers.nn-gdocs.tools.gdocs_list_folder]
approval_mode = "approve"
[mcp_servers.nn-gdocs.tools.gdocs_read]
approval_mode = "approve"
[mcp_servers.nn-gdocs.tools.gdocs_probe_doc]
approval_mode = "approve"
[mcp_servers.nn-gdocs.tools.gdocs_export_md]
approval_mode = "approve"
[mcp_servers.nn-gdocs.tools.gdocs_reply]
approval_mode = "approve"
[mcp_servers.nn-gdocs.tools.gdocs_suggest_insert]
approval_mode = "approve"
[mcp_servers.nn-gdocs.tools.gdocs_edit_replace]
approval_mode = "approve"
[mcp_servers.nn-gdocs.tools.gdocs_edit_append]
approval_mode = "approve"
[mcp_servers.nn-gdocs.tools.gdocs_doc_change_list_apply]
approval_mode = "approve"
```

---

### MCP reads are trimmed to save agent context

Whatever an MCP tool returns stays in the agent's context for the rest of the session, so `gdocs_read` returns the doc's text (pending suggestions applied, see below) plus `counts` of open comments, open suggestion threads and inline suggestion ranges, and `threads_awaiting_agent`, and nothing else by default, except `code_blocks` when the doc has any of Google's own code blocks: the [start, end] of each in the text. `threads_awaiting_agent` lists every open comment or suggestion thread in the whole doc whose last message is from a person: its `kind`, `id`, the text it is `on`, `last_message`, `author` and `time`. The CLI's `read` prints it too, above the text. When a count is nonzero and you'll act on the doc, read again with `include_comments=true` and/or `include_suggestions=true` (open threads only); `include_links=true` adds link targets. Narrow the text with `section` (words from a heading), `outline_only` or `tail_chars`. `gdocs_probe_doc` (CLI `probe-doc`) runs a lightweight Drive metadata probe (`version`, `modified_time`, `last_modifying_user`), fetching comments only when `include_comments=true` is passed. `gdocs_list_folder` returns `{"output_state": "ok", "folder_id": "...", "files": [...]}` for the folder and every folder below it, where each item in `files` holds `id`, `name`, `folder` (its path below the listed folder) and `modifiedTime`; `include_links=true` adds `mimeType` and `webViewLink`. The CLI's `read` prints the full result, except closed threads (a resolved comment, an accepted or rejected suggestion). Every read says in `closed_threads_left_out` how many of those it doesn't show; only the CLI can add them, with `--include-closed`.

**Pending suggestions in a read:** by default, `read` and `gdocs_read` give the text, links and headings as if every pending suggestion of the tab were accepted (`apply`), because agents follow a page that way. For a doc that anyone with its link can open, or when Drive doesn't say who can, the default is `exclude`: as if they were rejected. If Drive doesn't answer, it is `apply`. `--pending_suggestions` (MCP `pending_suggestions`) with `apply`, `exclude` or `mark` overrides that; `mark` shows them in the text as `[+SUGGESTED_INS:...]` and `[-SUGGESTED_DEL:...]`, and `--include-suggestions` (MCP `include_suggestions`) alone means `mark`. `pending_suggestions_note` says how many are pending and what the text does with them; with `--lines_with` and `--format text` it is on stderr. `applied_suggestion_ids` lists those that were applied. A doc without pending suggestions costs one request for its text, and one with some costs two, of the same version: if someone edits the doc between them twice, an explicit `apply` or `exclude` ends in `conflict`, and the default gives the text with the marks and says so in `warnings`. A program that parses the marks, or needs the text as it stands, passes `--pending_suggestions mark`.

## 4. CLI Quick Reference

```bash
# Check token refreshability & identity across all saved accounts (or one with -a):
nn-gdocs auth status
nn-gdocs -a agy auth status

# Browse shared folder:
nn-gdocs -a agy list-folder <FOLDER_ID>

# Read doc (text with its pending suggestions applied, clickable links, open comments and suggestion threads; --include-closed adds the closed ones):
nn-gdocs -a agy read <DOC_ID>

# Show the pending suggestions in the text, as [+SUGGESTED_INS:...] and [-SUGGESTED_DEL:...], as you need before you change the page:
nn-gdocs -a agy read <DOC_ID> --pending_suggestions mark

# Print only the lines that hold some words (any case), as plain text, each below its heading, and a table's row also below the table's first row:
nn-gdocs -a agy read <DOC_ID> --lines_with "rate limit" --lines_with 429

# The same as JSON, with lines (the lines found) and text (what is printed without --format):
nn-gdocs -a agy read <DOC_ID> --lines_with "rate limit" --lines_with 429 --format json

# Print only the doc's text, or a part of it, in place of JSON:
nn-gdocs -a agy read <DOC_ID> --section "Reviews" --format text

# A trial: in half of the Claude sessions, the first read of a page whose title ends in __contract, __HLD, __AA or __runbook prints the guide for writing such a page
# on stderr, below the result. writing_guide_print.py has the table of kinds, and ~/.local/state/NN_logs/tools/writing_guide_prints.jsonl a line for each such read, in both halves.

# Delete finished threads that this account started, for good (closed ones, and open comments whose text is gone and that end in an agent's Done).
# Google keeps no copy, so first save all threads, and pass the newest createTime or updateTime in that copy as --not-newer-than, which refuses a thread with anything newer.
# Look at the dry run, then run it again without --dry-run:
nn-gdocs -a claude read <DOC_ID> --include-closed > threads.json
nn-gdocs -a claude delete-dead-threads <DOC_ID> --comment-id <ID> --not-newer-than <TIME> --dry-run

# Lightweight Drive version/author probe (omits comments unless --include-comments is passed):
nn-gdocs -a agy probe-doc <DOC_ID>

# Read a doc as it was at a time in the past (Pacific time, or with Z or an offset): the text of the newest version up to then of those that Google lists.
# A busy doc has a few versions a day, not one for each edit, and Google can leave some out:
nn-gdocs -a agy doc_versions_list <DOC_ID>
nn-gdocs -a agy doc_version_read <DOC_ID> --as_of 2026-12-26T14:00 --output old.txt

# Export accepted Google Doc content to Markdown (.md) via Docs API PREVIEW_WITHOUT_SUGGESTIONS:
nn-gdocs -a agy export <DOC_ID> --output docs/my-doc.md

# Apply a whole doc_change_list in one call (one read, one write pinned to it, one verify; two when a #suggest doc gets both suggestions and header edits); prefer this over
# several single edit/suggest/comment/reply calls. Edits or suggests by the doc's #edit/#suggest header tag:
nn-gdocs -a agy doc_change_list_apply <DOC_ID> changes.json
#   changes.json: [{"op": "replace", "find": "old", "text": "new"}, {"op": "insert_after", "find": "x", "text": " y"},
#                  {"op": "append", "text": "..."}, {"op": "comment", "find": "x", "text": "why?"},
#                  {"op": "reply", "comment_id": "<ID>", "text": "done", "resolve": true}]  (resolve: only a thread an agent started)
#   A change may carry its own "doc" (an ID, URL or exact title); a missing, repeated (without "occurrence") or suggestion-touching anchor
#   is refused and listed while the rest apply; each applied text change returns its edited paragraph.
#   Add a table row below the row holding some text: {"op": "table_row_insert", "find": "alpha", "cells": ["a", "b"]}
#   Delete the row whose first cell is task-a (not a table's first row, nor one with a person's open comment or suggestion); the result has its cells:
#   {"op": "table_row_delete", "row_key": "task-a"}
#   or name it by all its cells, so that a row that someone has changed since stays: {"op": "table_row_delete", "cells": ["task-a", "unclaimed"]}
#   Set one cell by row key and column header, only if it still reads "expect" (a claim lock):
#   {"op": "table_cell_set", "row_key": "task-a", "column": "Owner", "expect": "unclaimed", "text": "tools_manager"}
#   Say that a suggestion answers a person's comment (see "Which suggestion answers which comment" below), with two fields on the change that makes it:
#   {"op": "replace", "find": "old", "text": "new", "answers_comment": "<ID>", "last_message_time": "2026-12-31T05:43:50.659Z"}
#   or afterwards: {"op": "note_answer", "comment_id": "<ID>", "last_message_time": "2026-12-31T05:43:50.659Z", "suggestion_ids": ["suggest.abc123"]}

# Propose a native green-bracket Suggested Edit:
nn-gdocs -a agy suggest-replace <DOC_ID> --find "old phrase" --replace "better phrase"

# Add a native text-anchored inline comment:
nn-gdocs -a agy comment <DOC_ID> --quote "exact phrase in doc" --text "Should we tighten this?"

# Reply to a comment or suggestion thread; --resolve is refused unless an agent account started the thread:
nn-gdocs -a agy reply <DOC_ID> --comment-id <COMMENT_ID> --text "Looks good!" --resolve
nn-gdocs -a agy reply <DOC_ID> --suggestion-id <SUGGESTION_ID> --text "Accepting this wording."

# Edit + clickable link (edit-replace, edit-insert, edit-append and edit-link make a Suggested Edit on a #suggest doc, unless only its header changes or --mode edit is passed):
nn-gdocs -a agy edit-replace <DOC_ID> --find "TBD" --replace "[NN Naming Rules](https://docs.google.com/document/d/.../edit)"
nn-gdocs -a agy edit-link <DOC_ID> --text "NN Naming Rules" --url "https://docs.google.com/document/d/.../edit"

# Reject an agent's bad/stale pending suggestion (refused for the user's), or delete your own:
nn-gdocs -a agy reject-suggestion <DOC_ID> --suggestion-id <SUGGESTION_ID>
nn-gdocs -a agy delete-suggestion <DOC_ID> --suggestion-id <SUGGESTION_ID>

# Create a new doc (Pageless + tables fitted to the fewest lines by default; pass --no-pageless for Pages mode). If the title ends in a subtype such as __HLD that has a guide, HLD_writing__runbook, writing_guide in the result links it. In the file, text such as <name> or an HTML tag stays as typed; only <ADDRESS>, <EMAIL>, [WORDS](<ADDRESS>) and <br> keep their Markdown meaning, and a bare address with a < in it becomes no link:
nn-gdocs -a agy create "My Doc" --from-md draft.md

# Link the names of NN docs that are already in a doc's text (refused on a #suggest doc; no words change; "links" in the result lists them):
nn-gdocs -a agy link_doc_names <DOC_ID> --dry-run
nn-gdocs -a agy link_doc_names <DOC_ID>

# Resize all tables in the first tab (or --tab TAB) to the column widths that need the fewest lines, at most 468 PT in all (US Letter less 1-inch margins), or up to 648 PT (the same paper sideways) for a table that would otherwise split words (skips unchanged widths):
nn-gdocs -a agy format-tables <DOC_ID> --dry-run
nn-gdocs -a agy format-tables <DOC_ID> --expected-revision-id <REV_ID>

# List Pageless tables wider than 648 PT in every doc in a folder and the folders below it (read-only; exit 1 if any):
nn-gdocs -a agy check-table-widths <FOLDER_ID>

# A doc's owner, last full review and approval are in Drive's file properties, not in its text; read shows them. Each command also changes the old header field if there still is one:
nn-gdocs -a claude doc_owner_set <DOC_ID> --owner AGENT
nn-gdocs -a claude doc_full_review_record <DOC_ID> --fingerprint <FINGERPRINT from check_cold_read>
nn-gdocs -a claude doc_approval_record <DOC_ID> --tag live --approved_by_user "THE USER'S WORDS" --said_in "WHERE THEY SAID IT"

# Replace body below the first horizontal rule in one live edit (--expected-revision-id is required). Without such a rule it replaces the whole tab, and is refused if that has header lines, unless the new text starts with header lines too, with a #tag if the old ones have one, and with #suggest if they have that:
nn-gdocs -a agy edit-replace-all <DOC_ID> --from-md body.md --expected-revision-id <REV_ID>
```

> **`edit-replace-all` concurrency guard:** `--expected-revision-id` (MCP `expected_revision_id`) is required and pinned via Docs API `writeControl.requiredRevisionId` so any edit since your last read is refused cleanly. The extra Drive `revisions.list` sole-editor check is **not** a safety guarantee on its own because Drive merges Google Docs revisions and can miss recent edits by others.

> **Inline link syntax & link preservation:** `suggest-replace`, `edit-replace`, `suggest-insert`, `edit-insert`, and `edit-append` automatically convert inline `[Title](https://...)` Markdown links into native clickable Google Docs hyperlinks (including inside Suggested Edits). Replacing a uniformly linked span preserves its existing hyperlink by default (`preserve_link=True` in MCP); pass `preserve_link=False` or an inline `[Title](url)` when changing the link target. When only some words of a link are changed, or given another address with `edit-link`, its other words keep their link.

> **Edit commands follow the doc's tag:** `edit-replace-all` (MCP `gdocs_overwrite_body_below_rule`) and `format-tables` can't make suggestions, so on a #suggest doc they are refused unless `--mode edit` is passed. A #suggest tag in the first tab covers every tab. `edit-replace`, `edit-insert`, `edit-append` and `edit-link` (of these, MCP has `gdocs_edit_replace` and `gdocs_edit_append`) read the doc's header tag on their own read. On a #suggest doc they make a Suggested Edit, unless the change lies wholly inside one header line (Parent, Index, Owner, Exports To, Status, Related, cold_read_frequency, Read to use, Read to change, To use or change SYSTEM, or To change how SYSTEM itself works, or a line of only tags) and leaves the #edit or #suggest tag alone; then the edit is direct. The result's `write_mode` and `mode_reason` say which, and after a suggestion `mode_reason` also says what to do if the change was PAC. (`edit-append` adds to the end of the doc, so there it always suggests without `--mode edit`.) `doc_change_list_apply` follows the same rule for each change, and `accept-suggestion` accepts an agent's suggestion on a #suggest doc only when all of it is such a header change. `--mode edit` (MCP `mode="edit"`) forces a direct edit. On a #suggest doc it is only for PAC (pre-approved changes, defined in NN_glossary); a change that alters a rule is PAC there only if the user approved it. The tool can't check that. `how_to_change` gives these rules, by the doc's tag and not by `--mode`: the command prints it with `read`, and in the result of each command that places a change or a comment in a doc's text; the MCP tools leave it out.

> **Pages whose home is a file:** a program writes the Google Docs of the pages in `src/nn/pinfo/docs_system/page_change/pages_with_file_as_home.json` from their files. Every command that changes a doc's text is refused for them, whatever their tag and also as a suggestion, and the reason names the command that changes the page (`page_change`). Comments, replies and reading work as for any doc; the commands that keep a doc's values in Drive leave its header alone. If the list can't be used, no doc's text is changed: these commands are an error, and the others go on with a warning.
>
> **Pages kept elsewhere:** some pages are kept by another program than Google Docs. Their list is `~/.config/nn-agents/pages_kept_elsewhere.json`, which a program writes; without the file, there are none. For their docs, all is refused that is refused for a page whose home is a file, and also `comment`, a comment in a `doc_change_list`, `rename` and `trash`. The reason gives the command that changes the page. Replies, `reject-suggestion`, `delete-suggestion` and `delete-dead-threads` go on working, so that old threads can be settled. If the list is there but can't be used, no doc's text is changed: all of these commands, and `doc_draft_save`, are an error for every doc, and reading goes on with a warning. The Google Doc of a page that the list calls `frozen` is out of date, so `read`, `export`, `check_cold_read` and `doc_full_review_record` take the text from the page's file in `~/NN-pages` or `~/NN-closed-pages`, and `text_from` in the result names it. `docs_text_save` takes it from there too; `docs_text_find` leaves these docs out, and names them in `docs_left_out`.
>
> #kiss: if someone changes the tag while a write is under way, the write may land as an edit instead of a suggestion. That is fine.
>
> **Bullets and headings in new text:** a line that starts with `- ` becomes a real bullet, and one that starts with `# ` to `###### ` a real heading. Lines that start with `1. `, `2. ` and so on, right below each other, become a new numbered list, or items of the numbered list right above or below them; `warnings` says when lines stay as typed, with the reason, and when items get other numbers than the typed ones; of several such lines, it names the first and counts the rest. In docs whose title ends in `__prompt`, `__instructions` or `__messages`, only `edit-replace-all` makes a new numbered list. Table cells and code blocks keep all of these as typed. `# ` also stays as typed in docs whose title ends in `__prompt`, `__instructions` or `__messages`, which may hold a file's exact source (only `edit-replace-all` makes headings there). The one exception: when the text to find names a heading by its `#` marks, the line that takes its place is a heading in such a doc too, of the level that its own `#` marks give. A line added after a heading is normal text. `**words**` stays as typed, because nn-gdocs can't make bold, and `warnings` says so, except in code and in docs with such a title; only `create --from-md` makes it bold.

> **What an edit keeps, also for reviewers of this code:** [tools__contract](https://docs.google.com/document/d/10M7Rzv0U7HwVpImiCrDsOZBjltm7GkhUb44Kg8amnAo/edit), section 2, "What every edit keeps, and which looks are promised", is the rule.
> - Except in the known gaps that the section names, an edit doesn't lose what is there, such as words, comments and links, unless it is meant to replace it, and the paragraphs outside the edit keep their looks, except for a list number, because Google counts. If a command can't promise this for a change, it writes nothing for that change. So any other loss is a bug.
> - The looks of the lines that an edit writes, such as their font, bullet or level, are promised only for the commonest edits, which the section lists. After any other edit they may come out differently. That is no fault, and no test should expect a certain look there.

> **Names of NN docs in new text:** the exact title of a Google Doc in the NN folder (section 3) becomes a link to it, if the title holds an underscore or starts with `NN `. Names in code, paths, web addresses and links stay plain, and so does a title that two docs share (the result's `warnings` say so). When linked text is replaced, its old link stays, unless the whole new text is one such name: then that name's link wins. To take the link off a name, replace it with the same text and `--no-preserve-link`; the doc change watcher links it again soon after. No name is linked by itself in docs whose title ends in `__prompt`, `__instructions` or `__messages`, or in comments; `[[TITLE]]` (below) is, except in comments. `read` shows a link to an NN doc by its exact title as `[[TITLE]]`, without the address, and `[[TITLE]]` in new text or in text to find means that link; `create --from-md` keeps it as typed in code (without an NN folder, reads show addresses, and `[[TITLE]]` in new text stays as typed, with a warning); for a title without an underscore or `NN ` at its start, such as `[[AGENTS]]`, the brackets stay too, and `warnings` gives the link to write, but not in docs whose title ends in `__prompt`, `__instructions` or `__messages`; `read --link_addresses` (or `--include-links`, MCP `include_links`) gives the addresses. The titles are kept for an hour in `~/.local/state/nn-gdocs/doc-titles/`.

> **Who hears what the user decides:** besides the doc's owner, `comment_thread_sweep` tells the agents that nn-gdocs notes for the doc when the user has decided on an agent's suggestion there or written a comment. After a write that made a suggestion, or posted a comment or reply that has a question mark or starts with Question, nn-gdocs notes the calling agent (`NN_AGENT_NAME`) in Drive's file properties, with the time, renewed at most once an hour; the owner and docs whose title starts with `NN Test` are left out. If it can't, `warnings` says so and the command's result stays as it was. Older docs also have names in their header, after `Notified of user edits:`; these count too, `export` leaves them out, and `human-edits-watch` ignores them. `read` lists all the names in `notified_agents`, or gives null if Drive didn't answer. `notified_agents_change DOC (--add AGENT | --remove AGENT | --remove_all) [--if_revision_id ID] [--dry-run]` changes them by hand; it has no MCP tool.

> **Which suggestion answers which comment:** an agent whose suggestion answers a person's comment doesn't reply there; `answers_comment` or `note_answer` notes the pair in Drive's file properties, at most 20 for a doc. `last_message_time`, the time of the last message in the thread that the agent has read, keeps a newer message from counting as answered: if there is one, the change is invalid, and the reason gives it. `read` shows the pair as `answered_by` in the open comment: `state` is `pending`, `accepted`, or `void` when a suggestion was rejected or withdrawn, or the person has written there since. `threads_awaiting_agent` leaves out a comment that is `pending` or `accepted`. `comment_thread_sweep` closes one 48 hours after the last acceptance, and until then `delete-dead-threads` keeps its accepted suggestions.

> **Words in and out of a page:** after `edit-replace`, `suggest-replace`, `edit-insert`, `suggest-insert`, `edit-append`, `edit-replace-all`, `doc_change_list_apply` or `doc_draft_apply`, or their dry run, `page_words` in the result has the words `added` and `removed`, and how many the tab has `now`, with its pending suggestions applied. When a change adds at least 20 words more than it takes out, and the tab then has more than 1,500, `page_growth` asks which lines are now the least useful; it only asks. Both are missing when no words changed, for a doc without a header, for NN_glossary, and for a title that ends in `__list`, `__glossary`, `__contract`, `__test_plan` or `__messages`. In a list for several docs, they stand in each doc's entry.

> **Cold reads:** `check_cold_read DOC` says whether a doc needs a cold read, from the record that NN's cold-read tools keep on ned-box: all of it after more than 100 changed words since the last read of the whole doc (`changed`), or only a read of the changed paragraphs after more than 10 words that no read has covered (`changed_a_little`). `--with_text` adds the text a cold read covers, and `--with_activity` the times when the doc last changed, and when a person last changed it or wrote a comment. A doc whose header has the line `cold_read_frequency: never` is exempt. When a doc needs a cold read of either kind, reads and edits say so in `cold_read`, except for a changed doc whose title ends in `__contract`: jobs read those, so there only a contract that was never read gets the reminder. Before you ask the user to read a contract, still make the read that is due (prose_review__AA, step 2). A single edit judges the doc as it stood just before that edit; `doc_change_list_apply` judges it afterwards.

> **`--dry-run`:** Pass `--dry-run` (CLI) or `dry_run=True` (MCP) to preview a write without modifying the doc.

### Watching for a Person's Edits

```bash
# Real-time human-edit monitor (one JSON line per settled answer, comment, reply, suggestion, or text edit;
# silent when quiet; ignores configured local agent accounts by default; persists emitted state across restarts):
nn-gdocs -a claude human-edits-watch <DOC_ID> --ignore-accounts agy,claude,codex --interval 10 --quiet-seconds 60 --settle-seconds 180

# Print current parsed answers and hashes as one JSON line and exit immediately:
nn-gdocs -a claude human-edits-watch <DOC_ID> --print-state
```

A `reply` event has `comment_id` for a reply on a comment, or `suggestion_id` for one on a suggestion; `quote` is then the suggested change. A reply on a suggestion shows up only when Drive raises the doc's `version`, usually within about a minute. A watch that restarts with its state file reports from its first read the replies posted meanwhile.

When Drive's `version` coalesces a human `Answer:` edit with a nearby ignored-agent edit (so `lastModifyingUser` reports the agent), `human-edits-watch` still emits the answer event tagged with `"coalesced_with_agent_edit": true` so downstream consumers know an agent edited the doc in the same window.

Each read uses a fresh client, so the one-hour OAuth access token refreshes during long watches. If the first read fails (wrong doc ID, account or login), `human-edits-watch` prints an error line and exits 1 at once; after that, it exits 1 with an error line once 10 reads in a row fail, so a dead watcher never looks like a quiet doc. Error lines go to stdout so watch-line harnesses see them.

### Output and Exit Codes

Every non-streaming `nn-gdocs` subcommand (and every MCP tool) conforms to the NN tool output convention ([tool_and_meta_tool_writing__AA](../../tool_and_meta_tool_writing__AA.md), section 3):

- **Stdout is one JSON object with `output_state`** (except `read` with `--lines_with` or `--format text`, which prints only text of the doc, and its errors only on stderr; `--format json` gives JSON with `--lines_with` too)**:** `"ok"` on success; `"unhealthy"` (`auth status`), `"not_found"`, `"conflict"` (the doc changed after it was read, so nothing was written), or `"refused"` (for example, text that occurs more than once without `--occurrence`, or a sole-editor or `overwrite=False` target-exists refusal) on exit `1`; `"error"` on exit `2` (with `"reasons": [...]`, which say so when a write got no clear answer and may have landed). `--help` prints text on stdout (exit `0`). `argparse` syntax/usage errors print nothing on stdout (exit `2`), while post-parse input validation errors (e.g. an empty text, bad `--interval`) emit `{"output_state": "error", "reasons": [...]}` on stdout and exit `2`. `human-edits-watch` keeps its streaming form (one line of JSON for each event, single-line errors on stdout, exit `1` on read failure, exit `130` on `Ctrl-C`).
- **Tries again by itself:** a request that Google refuses for its rate limit (HTTP 429, or 403 with a rate limit as its reason) is sent again after 5, 15 and 25 seconds, each up to 2 seconds longer at random, and one that gets no connection to Google after 1 and 3 seconds. A read that gets no answer, or a broken one, is sent once more, after 1 second. The refresh of the sign-in is tried again after 1 and 3 seconds in all these cases of a broken connection. A write that may have reached Google is never sent again: the error says what to do first, for most commands to read the doc, for `create` to look for the title in the folder, and for `delete-dead-threads` to run the same command again.
- **`--dry-run`:** every command that changes a doc takes it, except `create`, `comment`, `reply`, `reject-suggestion` and `delete-suggestion`.
- **Exit codes:** `0` succeeded, `1` clean refusal / target not found / `auth status` unhealthy, `2` usage error, bad arguments, missing account/token, API failure, or unexpected error (caught by a top-level handler so raw Python tracebacks never leak).
- **Stderr prefix:** every diagnostic line written by `nn-gdocs` starts with `nn-gdocs: `.
- **MCP tools:** return the same `dict` with `output_state`, also for `not_found`, `conflict` and `refused`. Any other error is raised as a tool error, except that `gdocs_doc_change_list_apply` returns a result that says what happened to each change, even when its state is `error`.
