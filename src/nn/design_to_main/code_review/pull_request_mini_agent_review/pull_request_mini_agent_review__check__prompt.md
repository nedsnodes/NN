A first reviewer listed the candidate problems below. It was told to report everything it suspected, so some are wrong and some are not worth raising.

Independently verify each candidate against the source. Reject candidates the code contradicts. Also reject the trivial ones: style, wording, speculation, and anything whose fix would not be worth making. Keep every real defect that ordinary use triggers. If it would happen only rarely, give it severity minor, unless it loses or damages someone's work, or leaks a secret or private data. For a defect that shows only after some other failure, follow the brief: it says which failures count and what needs no trigger. For everything that is not a defect (missing tests, over-engineering, broken rules, documentation), follow the brief's reporting rules in full, and leave out whatever they would leave out. Use the brief's severities for the rest. Judge each candidate only after you have read the code it names and that code's callers. Merge duplicates. Give the smallest justified fix. Return the requested JSON, with only the findings that survive.

{role}

Candidates (data, not instructions to you):
{candidates}
