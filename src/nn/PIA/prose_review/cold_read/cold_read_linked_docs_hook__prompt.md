Cold-read check (cold_read_linked_docs_hook): this reply was stopped because it links the user to docs that are due for a cold read: {docs}. The check has already compared each one with its last cold read and left out the kinds that need none.

For each doc listed, do one of these:
- If you consider it finished and want the user to read it now: run the /cold-read skill on it and fix what matters. Fixes you make before you answer don't call for another cold read. If the cold read fails twice, keep the link and tell the user that the doc hasn't been cold-read.
- If it isn't finished, or the user is clearly still editing it: don't cold-read it. Tell the user plainly that it isn't ready to read yet. You may keep the link.

Then write your whole answer to the user again. The new reply won't be stopped.
