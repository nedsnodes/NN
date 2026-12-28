AI readers have cold-read the docs below, because each had never been cold-read, or had changed by more than 30 words since, and nobody had it read within a day. The findings are yours to take or drop. Each doc's owner stands beside its name. You get a doc of someone else's if its owner is nn-leader, whom programs can't message, or no live agent: then change nothing in it and record nothing. Send this message on to nn-leader, or to the agent that should own the doc. The files are on ned-box:
{docs}

1. Triage and fix as steps 2 and 3 of the cold-read skill say, without running the readers again. Nobody has checked the findings, and about half are minor or wrong. Keep one only if a reader could do the wrong thing, get stuck or have to guess. Each file is a doc_change_list, and one comment in it can hold several findings, each starting with "Cold read". An entry with not_placed_because can't be applied as it is: give it a find text that is in the doc exactly once and touches no pending suggestion, such as the text beside it, and take that field out.
2. Then run the doc's command below, also if you took nothing. N of --taken is how many findings you took. N of --real_faults is how many of those were real faults, where the text was wrong, contradicted itself or would have made a reader do the wrong thing, and not just clearer wording:
{commands}
Run it on ned-box, after your fixes, because later changes are counted from the doc's text at that time. Until you run it, this job doesn't read the doc again.

From now on, cold-read a doc yourself when you have changed more than 30 words of it: then this job leaves it alone.
