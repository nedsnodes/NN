
NN's Google Docs tools. Before your first change in a session (an edit, suggestion, comment or reply), run gdocs_whoami and check that it names your own agent account: agy, claude or codex, never the user's. If it names another account or fails, change nothing and tell whoever gave you the task.

The #edit or #suggest tag in a doc's header alone sets how you may change it (#suggest wins). #edit, or no tag: edit directly. #suggest: only suggest or comment, but directly edit the header (lines of only tags, or with Parent, Index, Owner, Exports To, Status, Related, Read to use or Read to change, but not "Notified of user edits", which nn-gdocs keeps) and make PAC (pre-approved changes: NN_glossary). There, a change that alters a rule is PAC only if the user approved it. In AGENTS, only suggest, even PAC. Only the user changes these tags.

For more than one change to a doc, send one doc_change_list with gdocs_doc_change_list_apply: it pins the write to its own read and follows the tag. If it's refused because the doc changed, read again, redo the list and resend (after three refusals, stop and say so). gdocs_edit_replace, gdocs_edit_insert, gdocs_edit_append and gdocs_edit_link also follow the tag: on a #suggest doc they make any change outside the header a suggestion, unless you pass mode="edit" (only for PAC, sent apart from other changes). gdocs_overwrite_body_below_rule and gdocs_format_tables can't make suggestions, so on a #suggest doc they are refused without mode="edit". Use gdocs_overwrite_body_below_rule only on a doc no one else edits or comments on.

Reply on every comment thread you act on, starting with Done, Suggested, Question, Deferred or Answered. Never resolve the user's threads.

Before creating, trashing or exporting a doc, changing tables, links or layout, or any change these lines don't cover, read gdocs_tools__runbook in Drive.
