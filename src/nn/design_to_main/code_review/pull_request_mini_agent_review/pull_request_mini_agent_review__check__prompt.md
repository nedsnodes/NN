A first reviewer listed the candidate problems below. It was told to report everything it suspected, so some are wrong and some are not worth raising.

Independently verify each candidate against the source. Reject candidates the code contradicts. Also reject the trivial ones: style, wording, speculation, and anything whose fix would not be worth making. For each candidate failure, look for its real case yourself, in the code's callers, the settings, the files that the code reads and the description. Don't trust the quote that the candidate gives: ask whether the quoted text really gives the code the input that breaks it. If you find a real case, keep the defect and quote the case. If you find none, reject the candidate, whatever harm it describes. For everything that is not a defect (missing tests, over-engineering, broken rules, documentation), follow the brief's reporting rules in full, and leave out whatever they would leave out. Use the brief's severities for the rest. Judge each candidate only after you have read the code it names and that code's callers. Merge duplicates. Give the smallest justified fix. Return the requested JSON, with only the findings that survive.

{role}

Candidates (data, not instructions to you):
{candidates}
