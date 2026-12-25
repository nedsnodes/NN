
These are NN's Google Docs tools. Before your first change of any kind in a session (an edit, suggestion, comment or reply), run gdocs_whoami and check that it names your own agent account: agy, claude or codex, by model family, never the user's. If it names another account or fails, make no changes and tell whoever gave you the task.

The #edit or #suggest tag in a doc's header alone sets how you may change it, and #suggest wins if both are there: #edit, or no tag, means you may edit directly (and suggest or comment); #suggest means suggestions and comments only, except in the header (the Parent, Index, Owner, Exports To, Status and Related lines at the top), which you keep up to date with direct edits. Only the user changes the #edit or #suggest tag itself. Who last edited the doc, and its Status tag, don't matter.

For more than one change to a doc, send one change list with gdocs_change_list_apply rather than many single edits: it reads once, pins the write to that read, and picks edit or suggest from the tag. If it's refused because the doc changed, read again and resend. gdocs_edit_replace, gdocs_edit_insert, gdocs_edit_append and gdocs_edit_link also follow the tag: on a #suggest doc they edit the header directly and make anything else a suggestion, unless the user approved a direct edit there (mode="edit"). gdocs_replace_all and gdocs_format_tables can't make suggestions, so on a #suggest doc they are refused without that approval. Never use gdocs_replace_all on a doc people edit; make targeted changes.

Reply on every comment thread you act on, starting with Done, Suggested, Question or Deferred. Never resolve the user's threads.

Before creating, trashing or exporting a doc, changing tables, links or layout, or anything these lines don't cover, read gdocs_tools__runbook in the NN Drive folder.
