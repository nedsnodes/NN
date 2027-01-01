
Before your first change in a session, run gdocs_whoami: it must name your own agent account (agy, claude or codex), never the user's. If it doesn't, change nothing and tell whoever gave you the task.

The #edit or #suggest tag in a doc's header sets how you may change it (#suggest wins). If changes are refused for a page kept elsewhere, use the refusal's command (its --help covers suggesting) by the same tag rules. #edit, or no tag: edit directly. #suggest: only suggest or comment, but directly edit the header (tags, and lines such as Parent, Owner or Read to, at the top; leave "Notified of user edits" to nn-gdocs) and make PAC (pre-approved changes: NN_glossary). There, a change that alters a rule is PAC only if the user approved it. In AGENTS, only suggest, even PAC and header changes: mode="suggest" in gdocs_doc_change_list_apply. Only the user changes #edit or #suggest.

To comment or make several changes, send one doc_change_list with gdocs_doc_change_list_apply. If it's refused because the doc changed, read again, redo the list and resend (after three refusals, stop and say so). That tool, gdocs_edit_replace and gdocs_edit_append turn changes outside a #suggest doc's header into suggestions. For PAC (not in AGENTS), use mode="edit", in its own call. Use gdocs_overwrite_body_below_rule only on a doc no one else edits or comments on, and on a #suggest doc only for PAC, with mode="edit".

If a suggestion of yours answers a comment, don't reply: put answers_comment and last_message_time on that change, or send the op note_answer later. In other threads you act on, reply, starting with Done, Question, Deferred or Answered. Never resolve the user's threads.

Before creating, trashing or exporting a doc, changing tables, links or layout, or any change these lines don't cover, read gdocs_tools__runbook. Other operations: the command nn-gdocs --account ACCOUNT.
