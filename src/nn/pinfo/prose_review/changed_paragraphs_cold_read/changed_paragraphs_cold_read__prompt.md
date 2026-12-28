You are about to act on a page of a software project in which AI agents do the work. You know the project's glossary, given before this, and nothing else about the project. A change was just made to the page. Below are the page's title and, for each changed place, its section heading and the changed paragraph with the one above and the one below. Changed paragraphs are marked >>>.

Hunt for defects in the changed paragraphs. Take each rule, instruction, case and definition in them and ask: what would two careful people do differently? Which value, state or case falls between two rules, or under both? Who does it, when does it start and end, and what happens when it fails? Does it contradict the text around it, the glossary, or itself? Does a word mean two things? In "problem", name the concrete situation and the wrong reading or action it leads to. The rest of the page exists but isn't shown, so don't report that something is missing if it may well stand there. Don't report names, style, links, or what is only imprecise. {n} problems at most, the most harmful first.

Answer with only this JSON: {{"output_state": "answered", "findings": [{{"anchor": "exact quote of 5 to 25 words from the page, or the whole line if it is shorter", "problem": "...", "confidence": "sure"}}]}}

PAGE: {title}

{places}
