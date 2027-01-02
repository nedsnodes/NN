Owner: prose_review_system_manager

Parent: [prose\_review\_\_AA](../../prose_review__AA.md)

To use or change cold\_read, read: [prose\_review\_\_AA](../../prose_review__AA.md)

To change how cold\_read itself works (its rules, code or tests), also read: prose\_review\_\_contract (Drive only) · [mini\_agents\_\_HLD](../../../../agent_systems/mini_agents/docs/mini_agents__HLD.md)

---

# How the cold reads are built

For whoever reviews or changes \`NN\`'s cold reads, or the tools around them that check, cut and compare pages. All parts are built; the timer of least\_useful\_lines\_cut is off. The texts here give the outline and the reasons. Where the contract says more exactly what happens in a case, it holds. To run a cold read, the /cold-read skill and [prose\_review\_\_AA](../../prose_review__AA.md) are enough.

## 1. The job

A cold read has AI readers who have never seen a page look for what would mislead its real readers. What the cold reads must be good at, the most important first:

1. Find what misleads before agents act on it. An agent takes a wrong or ambiguous rule as an order.
2. Never let a read that failed count as a read.
3. Happen without anyone remembering.
4. Take little of the owners' time, and show the worst findings first.
5. Not make pages longer, because fixes tend to add words.

What they deliberately don't do:

- They change nothing in a page. The owner decides which findings to fix.
- They don't check whether a page is true, or what only the code or another page shows to be missing, because a reader sees only the page and our glossaries. Three exceptions: a reader of a test plan or a design also gets its contract, a reader of a contract's changes also gets the design, and a writer can have a text checked against its sources.

What makes them happen: the owner has to remember the read after a change, except of a contract, which the jobs read. For Google Docs, two timer jobs catch what was forgotten, and a hook stops a named agent on ned-box that asks the \`user\` to read a page whose read is due. For a page that is only a file, nothing does.

## 2. The main ideas

- **Fresh readers who know little.** Each is a new session with the page and our glossaries, so it stumbles where a newcomer would.
- **Several readers, each with its own question.** Each finds what others miss, so all their findings count.
- **The owner decides which findings are right, not a model.** A model that was to keep only the real ones dropped 12 of 48 known defects (2026-12-27).
- **One kept text decides what is due.** After a read that counts, a Google Doc's text is saved as its cold\_read\_snapshot. The hook and the jobs count the words that have changed since.

## 3. The parts

| **Part** | **Its job** | **Works with** | **Text** | **Contract, section** |
| --- | --- | --- | --- | --- |
| run\_cold\_read | Reads a whole page, fast or full. Only it knows when such a read counts | Saves the cold\_read\_snapshot | [run\_cold\_read\_\_HLD](./run_cold_read__HLD.md) | 1, 10 |
| changed\_paragraphs\_cold\_read | Reads only what changed, in seconds | Notes it in the cold\_read\_snapshot | below | 5, 10 |
| changed\_docs\_cold\_read | Two timer jobs that read what owners forgot, and send them the findings | Starts the two commands above | [changed\_docs\_cold\_read\_\_HLD](./changed_docs_cold_read__HLD.md) | 6 |
| cold\_read\_linked\_docs\_hook | Stops a reply that asks the user to read a page whose read is due, or to open one without a link | Claude Code's Stop hook, the cold\_read\_snapshot | below | 2 |
| page\_growth\_check | Counts the words that the fixes add | The list of changes | below | 7 |
| review\_results | Keeps what each reader found, and what came of it | All reads, and code reviews | below | 11 |
| least\_useful\_lines\_cut | Cuts the least useful lines of long pages. Its timer is off | Nobody | [least\_useful\_lines\_cut\_\_HLD](./least_useful_lines_cut__HLD.md) | 9 |
| glossary\_definition\_check | Tests a definition before it goes into a glossary | Nobody | below | 4 |
| blind\_compare | Says which of two texts AI readers prefer | Nobody | below | 12 |

nn-gdocs check\_cold\_read, which belongs to tools\_manager, compares a page with its cold\_read\_snapshot and says whether a fast read or one of the changed paragraphs is due. The limits of 10 and 100 words are set in its code, and nn\_gdocs\_check\_\_common.py here repeats them. The messages of our programs have a tool of their own, [tool\_message\_cold\_read\_\_HLD](../../tool_message_cold_read/docs/tool_message_cold_read__HLD.md). The code of these parts is in src/nn/pinfo/prose\_review/. Nothing checks which part imports which.

## 4. Data

All of it is on ned-box, in \~/.local/state, except where the table says otherwise. Git has none of it.

| **What** | **Where** | **If it is lost** |
| --- | --- | --- |
| cold\_read\_snapshots: each Google Doc's text at its last read of each kind, with the fixes made from it | nn-agents/cold\_reads/DOC\_ID.json | The hook and the jobs take the page for never read |
| The last full read: a fingerprint of the text | Drive, with the doc | The cold\_read\_snapshot still has the text |
| The jobs' records of reads, and the texts that show whether a page has settled | changed\_docs\_cold\_read/, records.json and kept\_texts.json | Without records.json, open findings are forgotten. Without kept\_texts.json, each page needs 20 hours to settle again |
| The log of results | NN\_logs/pinfo/prose\_review/review\_results/ | The counts of what readers are worth start anew |
| What was cut, and what owners put back | nn-agents/prose\_review\_system\_manager/least\_useful\_lines\_cut/ | The job could cut a line again that an owner put back |
| Cases in which a text misled an agent | nn-agents/prose\_review\_system\_manager/misled\_text\_cases/ | Nobody is reminded to try a new text on them |

Code reviews write their results to /var/lib/nn-merge-gate/code-review/review\_results. A nightly copy on the Mac has what is in \~/.local/state ([file\_restore\_\_runbook](../../../../operations/maintenance/docs/file_restore__runbook.md)).

## 5. Walks

**An agent finishes a page.** It runs run\_cold\_read. The readers start at the same time. The command joins their findings, puts the worst first, ties each to a quote, and saves the page's text as the cold\_read\_snapshot. The agent goes through the findings, drops those that the cold-read skill lets it drop, has page\_growth\_check count the words of its fixes, and applies them all at once, as suggestions on a \`#suggest\` page. When its reply ends, the hook puts the fixed text into the cold\_read\_snapshot, so the fixes don't make a new read due. If its kind gets a full read, the hourly job makes that once the page has settled and its turn has come.

**A manager changes more than 10 words in a contract that has been read before.** Once the page has been quiet for 20 minutes, the 15-minute job has the changed paragraphs read, also by contract\_promise\_checker, which looks for what would lead a coder or a tester wrong. It sends the manager the findings. The manager settles them and runs the command in the message, which records what was taken and moves the cold\_read\_snapshot on. Until then, no job reads that contract again.

**codex fails.** In a fast read, sentence\_restater, on a Claude model, reads in place of defect\_hunt, the output says so, and the read counts. In a full read, where defect\_hunt runs twice, nobody stands in. If both runs fail, the command ends with exit 2 and saves no cold\_read\_snapshot, so the page stays due. The other readers' findings are still in the list.

## 6. Rules for several parts

- **A read counts only if its readers gave usable answers.** Otherwise the exit is 2 and the page stays due. [run\_cold\_read\_\_HLD](./run_cold_read__HLD.md) names the readers that a read of a whole page can do without. A read of changed paragraphs can do without general\_prompt\_reader and the check of glossary entries.
- **How words are counted:** the fewest that must be added, removed or replaced to turn one text into the other. More than 100 since the last read of the whole page make that read due. Otherwise, more than 10 that no reader has seen make a read of the changed paragraphs due. [prose\_review\_\_AA](../../prose_review__AA.md), the cold-read skill, the notice of the jobs and the contract name these limits too, so change them together.
- **The list of findings doesn't say who found what,** so that owners judge the finding and not the model. Exception: writing\_guide\_checker, whose findings they check against the guide.
- **Private texts:** no code stops a page from going to another company's model. Whoever runs the read chooses the readers as [external\_projects\_\_AA](../../../../external_projects/external_projects__AA.md) says. The jobs read only Google Docs in \`NN\`'s folder.

## 7. Decisions

- **The limits are 100 and 10 words.** For up to 300 changed words, a read of the changed paragraphs found as many real problems in them as a fast read, far cheaper. But it missed contradictions with the rest of the page, more of them in larger changes, and its page reader found only 6 of 12 such contradictions (2026-12-29). The 10 is a guess.
- **The kind of page decides between a fast and a full read, not what the last read found.** Nearly every read finds something: a full read after a second fast one with findings would have come in 94 of 106 cases, and for the same number of findings to sort, a full read then found no more problems than another fast one (2026-12-28). There is no level between the two either.
- **Owners don't read changed contracts, the jobs do.** Only 53 of 126 sessions made the check of changed promises that was asked of them, though 10 of 12 such checks found a serious point (2026-12-31). For other kinds the owner's duty stays, because the hourly job couldn't keep up with 60 to 130 pages a day.
- **Owners may drop a finding for the reasons that the cold-read skill gives.** On five pages, that rule fixed about 43 of 50 findings. To fix all by default brought about 6 more, among them some that the \`user\` had turned down (2026-12-28).
- **Nobody judges how the owner settled a finding.** An \`arbitrator\_agent\` was tried on points that the \`user\` had decided: one judge refused 11 of 18 that the \`user\` wanted fixed, and two others agreed to nearly everything (2026-12-28).

## 8. Not built yet, and open

- No program notices that a page that is only a file needs a read, and check\_cold\_read never says that a full read is due. prose\_review\_system\_manager decides.
- \`#not\_user\_approved\` Ideas for the full read, none shown to be worth its price: the writer says what matters on the page before it sees findings; a reader names causes, not places; of several shortened copies, the shortest that still says nearly everything is kept.
- The code of reader\_report, a trial that ended on 2026-12-31, is still on main (contract, section 8). prose\_review\_system\_manager has it taken out.

# Single parts

## changed\_paragraphs\_cold\_read

**Its job:** read a small change in seconds, for 2 to 8 cents. For a Google Doc it finds the change itself, from the cold\_read\_snapshot, and notes there what was read. There it refuses a change of more than 100 words and names the command for the whole page, except in a contract that has been read before. For a file there is no limit.

**How it works.** Each changed paragraph goes to a reader with its neighbors, the heading and the glossaries. That reader is told to hunt for problems: on the same model and effort, this found 34% of the known harm in place of 16% (2026-12-28, results: \~/.local/state/nn-benchmark-systems/cold\_read\_untried\_efforts\_2026-12-28). Beside it run:

- general\_prompt\_reader, with the simplest prompt. Without --no\_hurry nobody waits for it, so what it hasn't found when the others end is dropped.
- The page reader, if there is an old text: it gets the whole page and looks only for contradictions between the change and the rest.
- A check of names that are nowhere on main yet, and, in a glossary, of changed entries against all others.
- contract\_promise\_checker, for a contract: it also gets the design, and takes some minutes.
- The source checker, only with --sources.

**Decisions.**

- The page reader was added because readers of paragraphs missed 5 contradictions with the rest of the page in 20 changes of 31 to 100 words, and 11 in 18 changes of 101 to 300. Of 12 such contradictions it found 6. The smallest change tested had 12 words.
- The reader of paragraphs, general\_prompt\_reader, the page reader and contract\_promise\_checker all stay: each was worth its price in 56 reads (up to 2026-12-31).
- The source check is an aid that the writer asks for, and blocks nothing: it saw only 4 of 17 mistakes that could be seen from the sources, but raised no false alarm on 32 clean messages. Sol saw 8, with a false alarm on 27 of the 32 (result: \~/.local/state/nn-agents/prose\_review\_system\_manager/fact\_checker\_2026-12-30/RESULT.md). The writer names the sources, because code can't know them. If one is missing, a right claim can look unsupported.

## cold\_read\_linked\_docs\_hook

**Its job:** at the end of a named agent's reply it does three things. It asks for the read that a page lacks which the agent wants the \`user\` to read. It gives the link to one of our pages that the agent asks the \`user\` to open without linking it. And it moves the text in the cold\_read\_snapshot on to the text with the fixes, at the session's first stop after a read.

**Limits that a change must respect.**

- The reply has already reached the \`user\`. The hook can only make the agent add to it.
- It asks once about the same version of a page, and lets the next reply through. So its silence doesn't prove that a page was read. It never asks for a read of a \`\_\_list\`, because agents link one to point at an item.
- Edits that others made between the read and that stop count as read too, because the hook can't tell them apart. If a session parks or is ended by another hook, no Stop hook runs, and the fixes count as changes until a later reply of that session runs it.
- The cold\_read\_snapshot holds all tabs of a doc, so after a read of one tab the hook won't ask about the others.
- On the Mac only the check for links runs, because the cold\_read\_snapshots are on ned-box.
- An error never stops a reply. It goes into errors.log, in \~/.local/state/nn-agents/cold\_read\_linked\_docs\_hook.

**Decisions.**

- Patterns in code decide whether a line asks the \`user\` to read or open something, not a model, because the hook runs at every reply. Of 21 reminders about a link, 14 were right (2026-12-29). That is enough: a wrong one costs the \`user\` a needless line, and a missing link costs them a search.
- Both checks are in one hook, so that the agent gets one message, and a page without a link doesn't escape the first check.
- The titles and addresses come from the list that nn-gdocs keeps, because asking Google would slow down every reply. The hook keeps its own copy, because nn-gdocs deletes that list whenever a doc is created, renamed or trashed. So the copy can lack the newest pages.

## page\_growth\_check

It adds up the words that a review's fixes put into a page. The limit is no net growth. If the fixes are over it, the agent shortens them once, and then applies them even if they are still over it. Words in table rows and cells aren't counted. When agents counted for themselves, pages grew by 5.4% a review, and with a limit of 3%, which worked as an allowance, the fixes of all 26 counted reviews added words (2026-12-28 to 30). The agent checks its fixes against the old text last, after any shortening, because that can lose a condition.

## review\_results

**Its job:** one log for all kinds of reviews, code reviews too, from which we see what each reader is worth. A run has one line in runs.jsonl, and what became of its findings has lines of its own in outcomes.jsonl, so two programs can write at any time.

**Decisions.**

- What owners took is known only for the jobs' reads, because only there do owners record it. For other cold reads of Google Docs, a timer compares the page after 3 to 48 hours: a finding whose quote is gone counts as probably taken. On 8,834 findings that gave 17.8%, where the truth was 20.3% (2026-12-30). Asking every agent to record it would cost a step each time for a number that is hardly better. Of reads of files, nothing is known.
- The two kinds of numbers stand in columns of their own and are never added up.
- Each kind of review keeps its own words for severity, because "minor" in a code review isn't "lost\_time" in a cold read.
- The version of a prompt is a hash of its prompt, answer-format and setup files, without the glossaries, because with them nearly every day would be a new version.

## glossary\_definition\_check

**Its job:** try the wording of a glossary entry on one reader of each company whose agents we use, because agents of all three read the same entries.

- A reader gets all glossaries, with the new wording in place of the old. Only a reader who sees the other entries can say which it contradicts.
- Several wordings are tested in one run, each with fresh readers who don't know of the others.
- Each reader applies the entry to examples, explains it back, and names words with two meanings. Nearly every entry gets such words, so they don't make a run fail. The caller weighs them: what all three name deserves the most attention. Code doesn't join the lists, because it can't tell that two phrases mean the same problem, and no model judges the explanations, because only the caller knows what is meant.
- One wrong answer can be chance, so the caller tests that wording once more. If the same reader gets the same example wrong again, the wording fails.

## blind\_compare

**Its job:** judges of three companies give each of two versions a number, without knowing which is new. The \`user\` wants it in every A/B test of two versions of a text (nn-leader's chat, 2026-12-30). Nothing makes agents run it.

- It is blind because a judge that knows which version is new tends to favor it. So the brief has no names.
- Only the difference counts, because a judge's number for one text depends more on the judge than on the text.
- Each judge is asked twice, once in each order, because some favor the text that comes first. A judge with one answer is left out.
- It shows what AI readers prefer, not how well agents work with a text, so jobs done with each version still decide. If it turns out to foresee nothing, the command goes. Compare only finished versions: in the first run, a placeholder in the old text explained much of the difference.
- The log keeps the two texts only as hashes, with the judges' numbers and explanations.
