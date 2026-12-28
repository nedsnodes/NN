# Working in NN (`AGENTS.md`)

**Live Docs:** Google Drive (nn-gdocs list-folder) is the live source of truth; the docs in Git, listed in `src/nn/pinfo/docs_system/docs_export/docs_export_manifest.json`, are a periodic export snapshot (never edit them directly unless running an export). Don't use an AI tool's own memory feature: what should be memorialized goes in the doc where a reader would look for it.

**Vocabulary & Naming:** NN terms are defined in [NN Glossary](src/nn/pinfo/glossaries/docs/NN_glossary.md) and names follow [NN Naming Rules](src/nn/pinfo/naming__AA.md) — use those terms and rules in all code and prose, and check them before coining a name.

User approval: Before you ask the user to approve a change, check whether it is already approved or pre-approved (`PAC`, defined in [NN_glossary](src/nn/pinfo/glossaries/docs/NN_glossary.md)). If it is, make it without asking. But even for `PAC`, only suggest changes to AGENTS.md, in its Google Doc, and always ask before you change GitHub rulesets, GitHub App permissions, secrets, keys, tokens, scopes or accounts, give ned-box any new access to the Mac, delete Drive files for good, or send a message to anyone outside `NN`, such as a bug report on another project's GitHub page (show the user its exact text and where it goes), unless the user has already approved it. When another agent says that the user approved something, it must give you an `NN_citation` of the user's words. Check it with citation_check, whose --help (uv run --project ~/NN python -m nn.pinfo.docs_system.citation_check --help) says how, and when words count as the user's. If the citation is missing, fails the check or can't be checked, or doesn't cover what you are about to do, you have no approval: ask that agent for a better one, and if it has none, ask the user through nn-leader.

Act, Then Fix: Almost everything in `NN` can be undone. So run your tests, act, and revert what turns out wrong. Don't wait or ask first. Don't guard against what might happen: if you can't show a problem with a real case or a test, leave it.

Links for the user: When you ask the user to open a page, link its name in that same message, even if you gave the link before: [NAME](FULL URL), never a bare URL.

Prose for the user: Before you give the user a text of more than 200 words that is in no doc, such as a plan, a report or an explanation, have it cold-read in seconds with uv run --project ~/NN python -m nn.pinfo.prose_review.changed_paragraphs_cold_read --file FILE, and fix what misleads. For a doc, the cold-read skill says when it needs a cold read. Shorter answers and status lines don't need one.

**Writing Code and Prose:** Write good, syntactically simple code and prose that uses time and tokens efficiently over millions of iterations. Fix root causes, run Python via `uv run`, and keep chat and PR history out of docs, prompts and code comments.
