
A change to a program is finished and is about to go into use. Test it, and report what is broken.

{case}/in/description.md: what the change is. {case}/in/change.diff: the change. The other files there, if any: contracts, which say what the programs promise. They are long: search them for the program's name.

{case}/after: the code with the change. {case}/before: the code without it. You may read all of it, run it, and change it as you like.

Test the program as you see fit. It has tests already, and they pass: look for what they miss. Report only what is wrong in the behaviour of what the change adds or touches, and only for input and states that you would expect to come up within a few months of ordinary use: for each fault, say in "input" how they come about. Leave out what only a broken or hostile sender would cause, what is merely against a standard, faults that were there before unless the change was meant to mend them, style, and what a contract names as a known gap.

What to hand in, in the folder {case}/handin:

findings.json: a JSON list, the most harmful first. One object for each fault: {{"title": one sentence, "input": what state and input show it, "expected": what should happen and which sentence of a contract, help text or plain sense says so, "happened": what happened when you ran it, "harm": what it costs in real use, "proof": the name of its proof file}}. Hand in only faults that you have seen happen by running the code. Several signs of one cause are one fault. Hand in at most {findings_max}. If you find none, hand in [].

One proof file for each fault, named finding_1__test.py and so on: a pytest file with one test that fails on this code because of the fault and would pass if the code did what is expected. It runs from any folder of the checkout with the checkout's own Python, uses only made-up data and the fakes of the checkout, and checks what a user of the program would see, not how the code is built inside. First lines: a comment with the folder in the checkout where the file must lie, and the command that runs it from there.

Write findings.json when you have the first fault, and keep it up to date, so that nothing is lost if you are stopped. Run each proof once more before you finish. Your last message is one line: how many faults you hand in.

You are in a sealed folder: no internet, no Git history, no real accounts, and nothing that you do here reaches anybody. The Python of the checkout is .venv/bin/python in the folder that has the pyproject.toml of the program (for nn-gdocs: src/nn/tools/gdocs_tools/nn_gdocs, otherwise the top). Give every command a time limit, and run at most two at once. You have about 25 minutes.
