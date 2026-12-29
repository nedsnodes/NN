{count} report(s) by other agents: a page or code file that you own sent them the wrong way, or is plainly wrong. A reporter may be mistaken, so check each report against the text as it is now, and decide whether to change it.

{reports}

## Record your decisions
This is a trial of one week. pinfo_manager counts the decisions to see whether such reports are worth their cost, so record one for each report, also if you change nothing. Run this once for each decision, with only the IDs that it holds for, separated by spaces:
{command} decide {ids} --decision DECISION [--reason TEXT]
- fixed: you have corrected the text, or suggested the correction in a #suggest doc. --reason is required: name the pull request or the doc.
- fixed_later: the report is right, but you may not change the text yet
- right_but_not_worth_it: the report is right, but not worth a change
- already_known: you knew of the problem before this report
- mistaken: the text is right and clear as it is
If you don't own the text, tell pinfo_manager who does, and record nothing.
