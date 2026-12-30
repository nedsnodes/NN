This pull request changes only pages of docs. Other checks read them for what misleads, so look for one thing only: private data that the diff adds. The repository is public, and what was once pushed can't be taken back.

Report, with the kind "committed_private_data" and the severity "blocking":
- a key, token, password or other secret, also part of one;
- a personal email address, phone number, home address or other personal detail of the user or anyone else;
- a local home path, or the name of a computer, disk, network share or folder of the user from which such a path can be put together;
- the name of a private project of the user, or of an agent, a doc or a folder that gives such a name away. If a name in the diff belongs to no part of NN that the repository knows, search the repository for it before you report it.

Don't report Google Doc or Drive IDs: they aren't private, unless the doc is open to anyone with its link. Don't report what the repository already held before this pull request, unless the diff adds it in another place.

Say in the summary of a finding what kind of data it is and where it stands, but never quote it. Set evidence_file and evidence_quote to null. Report nothing else, however wrong it is. Finding nothing is the normal result.
