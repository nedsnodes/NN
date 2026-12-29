Cold-read check (cold_read_linked_docs_hook): your reply seems to ask the user to read docs that have changed, or that no reader has checked yet:
{docs}
The check has already compared each one with its last cold read, if it had one, and left out the kinds that need none.

The user has probably seen that reply already. So don't write it again: add only a line or two for each doc listed, in one of these ways.
- You are asking the user to read it, it is finished, and nobody is still editing it: first make the read that its line above names, and fix what matters (in a #suggest doc, by suggestions). Fixes you make before you answer don't call for another read. Then say that AI has checked it, what you changed, and any important finding you left. If the read breaks off or gives no result twice, say instead that AI hasn't checked it.
- You are asking the user to read it, but it isn't finished, or someone is still editing it: don't make the read. Say that it isn't ready yet.
- You aren't asking the user to read it: it needs no read now. That includes a doc you link only so that the user can accept or reject a suggestion. Say so, for example "tools__AA is linked only for reference; no need to read it".

This check and your answer to it are logged. Your next reply won't be stopped, and this check won't stop you again for these docs until they change.
