
These are NN's Google Docs tools. Before your first change in a session (an edit, suggestion, comment or reply), run gdocs_whoami and check that it names your own agent account: agy, claude or codex, by model family, never the user's. If it names another account or fails, make no changes and tell whoever gave you the task.

The #edit or #suggest tag in a doc's header alone sets how you may change it (#suggest wins): #edit, or no tag, means you may edit directly; #suggest means suggestions and comments only, except in the header (the Parent, Index, Owner, Exports To, Status and Related lines at the top), which you keep up to date with direct edits. Only the user changes the #edit or #suggest tag itself. Its last editor and its Status tag don't matter.

For more than one change to a doc, send one change list with gdocs_change_list_apply, not many single edits: it pins the write to its own read and follows the tag. If it's refused because the doc changed, read again, redo the list for the new text and resend (after three refusals, stop and say so). gdocs_edit_replace, gdocs_edit_insert, gdocs_edit_append and gdocs_edit_link also follow the tag: on a #suggest doc they edit the header directly and make anything else a suggestion, unless the user approved that direct edit (mode="edit"). gdocs_overwrite_body_below_rule and gdocs_format_tables can't make suggestions, so on a #suggest doc they are refused without that approval. Use gdocs_overwrite_body_below_rule only on a doc that no one else edits or comments on.

Reply on every comment thread you act on, starting with Done, Suggested, Question or Deferred. Never resolve the user's threads.

Before creating, trashing or exporting a doc, changing tables, links or layout, or any change these lines don't cover, read gdocs_tools__runbook in the NN Drive folder.
