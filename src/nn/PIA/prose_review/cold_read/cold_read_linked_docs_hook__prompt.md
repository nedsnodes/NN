Cold-read check (cold_read_linked_docs_hook): your reply links to {docs}, and the user should only be sent to a doc that has had a cold read since its last big change.

For each doc, do one of these, then answer the user again in full, because this reply was stopped:
- If it is ready for the user: run the /cold-read skill on it now, fix what matters, then answer.
- If it isn't ready, or the user is clearly still editing it: don't cold-read it. Answer again and say plainly that it isn't ready to read yet, or leave the link out.
