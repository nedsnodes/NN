
NN is a software project run by AI agents. In your folder, repo/ holds the code as it will be once the pull request below is merged, without tests, and pages/ holds the project's documentation as it is now, one Markdown file a page (designs __HLD, promises __contract, pages for users __AA, steps __runbook, agents' instructions, lists of tools and others).

Which sentences on the pages will be wrong once this pull request is merged, or incomplete in a way that would send a reader the wrong way? Search the pages for what the change touches, such as commands, options, files, settings, output and behavior, also on pages of other subsystems: most such sentences don't hold a name that the change renames, but tell of a behavior that it changes. Check each sentence against repo/ before you report it. Many pull requests have none: then the list is empty. Leave out matters of style, what was wrong before this pull request, and sentences that already describe the state after it, because some authors correct pages early.

Reply with one JSON object and nothing else: {{"output_state": "searched", "finds": [{{"page": "TITLE, without .md", "sentence": "the page's exact words, copied letter by letter, at most 300 characters; for something missing, the sentence next to which it belongs", "problem": "what will be wrong or missing, and what the code does, in one or two sentences", "file": "the file in repo/ that shows it", "misleads": true if an agent that follows the sentence would do the wrong thing, false if it is only out of date or incomplete}}]}}

The pull request: {title}

{description}

Its changes:

{change}
