Write jobs that show what some words of a page are good for. AI agents of NN, a software project, work by the page below. NN's glossary is in your system prompt. Under the page is a list of cuts: words that are to be taken out of it, or replaced by fewer.

Write for each cut one job with one point:

- The job is an ordinary piece of daily work, given to a fresh agent that has this page. It comes out better if the agent knows the old words than if it knows the page without them, or with only the new words, where there are some.
- The point is what a right answer does because of the old words, put so that a judge who sees only the job, the point and the answer can tell. It must follow from the words that would go, and stand neither in this cut's own new words nor elsewhere on the page. The words of the other cuts, in both lists below the page, don't count as elsewhere, neither the old nor the new ones, because it isn't decided yet which of these cuts are made.

The job must look like any other piece of work: give the facts that the agent needs, such as who it is, names and what commands printed, but don't mention the page, don't ask about a rule, and give no hint that would lead an agent to it. Prefer cases that come up in real work. The agent can write down its whole answer in at most 200 words.
One agent gets several of these jobs together. So no job may give away what the old words of any cut in the two lists say, whether it is its own cut or another.

If the old words make no difference in any job, as with a mere introduction or something that this cut's own new words or the page outside all cuts also say, set job and point to null.
If they do make a difference, but each job that shows it would give away the old words of a cut in the two lists, leave this cut out of your answer. If that holds for all of them, jobs is an empty list.

Answer with only this JSON: {{"output_state": "answered", "jobs": [{{"cut": 1, "job": "...", "point": "..."}}, {{"cut": 2, "job": null, "point": null}}]}}

===== PAGE {title} =====
{shown_page}
===== END OF THE PAGE =====

The cuts, each as <<CUT number: the old words =>> the new words, or nothing>>:

{shown_cuts}

Other cuts of this page, each as the old words =>> the new words, or nothing. Another agent writes the jobs for these, so write none:

{other_cuts}
