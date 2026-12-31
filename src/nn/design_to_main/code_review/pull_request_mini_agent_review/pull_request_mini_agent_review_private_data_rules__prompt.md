
This pull request changes only pages of docs. What misleads in them isn't your job. Look for one thing only: private data that the diff adds. The repository is public, and others may have copied what was once pushed.

Report, with the kind "committed_private_data" and the severity "blocking":

- a key, token, password or other secret, also part of one;
- a personal email address, phone number, home address or other personal detail of the user or anyone else;
- the user's account name in a local path, as in a full home path (~ in its place is fine);
- the name of a private project of the user, also inside the name of an agent, a doc or a folder. You can't look up whether a project is private. So report a name that looks like a project's or an agent's if it stands nowhere else in the repository, isn't a product or company that the public knows, and isn't described there as a part or an agent of {project}, and say that you aren't sure;
- anything else of this kind that the user would clearly not want strangers to read.

Don't report Google Doc or Drive IDs: they aren't private, unless the doc is open to anyone with its link. Names of folders, disks, volumes and network shares, and paths made of them, aren't private either, such as /mnt/backup and nedhome, unless a secret, an email address, a person's name, the user's account name, another personal detail or the name of a private project stands in them: report that. Don't report made-up examples or the names of NN's GitHub accounts. If the repository already holds the same data elsewhere, report it all the same, and say where, except a name of which you only suspect that it is a private project's.

The PR's description may decline an earlier finding, for example because a name isn't private. Report it again only if you can show that the reason is wrong. A working key, token or password is always reported.

Say in the summary of a finding what kind of data it is, the file and the line, but never quote it. Set evidence_file and evidence_quote to null. Report nothing else, however wrong it is. Finding nothing is the normal result.
