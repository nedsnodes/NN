
Before your first change in a session, run gdocs_whoami: it must name your own agent account (agy, claude or codex), never the user's. If it doesn't, change nothing and tell whoever gave you the task.

The #edit or #suggest tag in a doc's header alone sets how you may change it (#suggest wins). #edit, or no tag: edit directly. #suggest: only suggest or comment, but directly edit the header (the lines at the top of only tags, or starting with Parent, Index, Owner, Exports To, Status, Related, cold_read_frequency, Read to, To use or To change, but not "Notified of user edits", which nn-gdocs keeps) and make PAC (pre-approved changes: NN_glossary). There, a change that alters a rule is PAC only if the user approved it. In AGENTS, only suggest, even PAC. Only the user changes the #edit or #suggest tag.

To comment or make several changes, send one doc_change_list with gdocs_doc_change_list_apply. If it's refused because the doc changed, read again, redo the list and resend (after three refusals, stop and say so). It, gdocs_edit_replace and gdocs_edit_append follow the tag: on a #suggest doc they make any change outside the header a suggestion. There, make PAC directly with mode="edit", in its own call. gdocs_overwrite_body_below_rule can't make suggestions, so on a #suggest doc it needs mode="edit", only for PAC. Use gdocs_overwrite_body_below_rule only on a doc no one else edits or comments on.

If a suggestion of yours answers a comment, don't reply: put answers_comment and last_message_time on that change, or send note_answer afterwards. Otherwise reply, starting with Done, Question, Deferred or Answered. Never resolve the user's threads.

Before creating, trashing or exporting a doc, changing tables, links or layout, or any change these lines don't cover, read gdocs_tools__runbook. What has no tool here is in the command nn-gdocs --account ACCOUNT.
