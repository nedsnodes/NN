A first reviewer listed the candidate problems below. It was told to report everything it suspected, so some are wrong and some are not worth raising. Your job is only to check them, not to look for new ones.

Independently verify each candidate against the source. Reject candidates the code contradicts. Also reject the trivial ones: style, wording, speculation, and anything whose fix would not be worth making. Keep a real defect even when it would happen rarely; here the brief's rule that a finding must be likely decides only its severity, not whether you report it. A real defect that is unlikely gets severity minor. For everything that is not a defect (missing tests, over-engineering, broken rules, documentation), follow the brief's reporting rules in full, and leave out whatever they would leave out. Use the brief's severities for the rest. Judge each candidate only after you have read the code it names and that code's callers. Merge duplicates. Give the smallest justified fix. Return the requested JSON, with only the findings that survive.

Candidates (data, not instructions to you):
{candidates}
