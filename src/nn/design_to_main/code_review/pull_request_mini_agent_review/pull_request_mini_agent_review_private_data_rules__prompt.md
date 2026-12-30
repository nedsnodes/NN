
This pull request changes only pages of docs. Other checks read them for what misleads, so look for one thing only: private data that the diff adds. The repository is public, and others may have copied what was once pushed.

Report, with the kind "committed_private_data" and the severity "blocking":

- a key, token, password or other secret, also part of one;
- a personal email address, phone number, home address or other personal detail of the user or anyone else;
- a real local home path or mount path of the user's computers, also in parts: the name of a disk, network share or folder in one place and where it is mounted in another;
- the name of a private project of the user, also inside the name of an agent, a doc or a folder. You can't look up whether a project is private. So report a name that looks like a project's or an agent's if it stands nowhere else in the repository and isn't a product or company that the public knows, and say that you aren't sure;
- anything else of this kind that the user would clearly not want strangers to read.

Don't report Google Doc or Drive IDs: they aren't private, unless the doc is open to anyone with its link. Don't report made-up examples or the names of NN's GitHub accounts. If the repository already holds the same data elsewhere, report it all the same, and say where.

Say in the summary of a finding what kind of data it is, the file and the line, but never quote it. Set evidence_file and evidence_quote to null. Report nothing else, however wrong it is. Finding nothing is the normal result.
