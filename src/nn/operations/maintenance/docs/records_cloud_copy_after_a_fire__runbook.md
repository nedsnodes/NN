Owner: maintenance_manager

Parent: records\_cloud\_copy\_\_HLD (Drive only)

---

# How to get NN's records back after a fire: the steps

- When to read this: when ned-box, the Mac and their backup disks are all lost, and you need the agents' sessions, logs and experiments. If one of them still works, first look there: [file\_restore\_\_runbook](./file_restore__runbook.md), in the folder src/nn/operations/maintenance/docs of github.com/nedsnodes/NN, says how.
- This works only once the `user` has set up the cloud copy (records\_cloud\_copy\_set\_up\_\_runbook (Drive only)) and a first upload has succeeded. Before that, there is nothing at Backblaze.
- Who does it: the `user`, or someone who has what the `user` prepared for this case.
- Done when: every compressed archive is restored, or step 7 told you to go on without the missing ones, and the cap is set and the master key replaced again (step 8).

The records are at Backblaze, a storage company, in encrypted files called compressed archives. They hold what was on ned-box up to the last nightly copy before the fire. You need a Mac, a way to sign in to the Backblaze account, and the secret encryption key. The `user` prepared both when the copy was set up.

1. Get out what the `user` prepared, and follow it until you have the sign-in for Backblaze and the secret encryption key.
2. On the Mac, install Homebrew, a program that installs others, as [brew.sh](https://brew.sh) says. Then run this line in the app Terminal:  
brew install git uv age zstd
3. Get `NN`'s code, which is public, with this line:  
git clone https://github.com/nedsnodes/NN.git \~/NN
4. Sign in at [backblaze.com](https://www.backblaze.com). In the left menu, under B2 Cloud Storage, click "Buckets". It shows the size of all compressed archives together: the Mac needs that much free space, and a little more.
5. In the left menu, click "Caps & Alerts", then "Edit Caps", and note the cap for downloads that stands there, for step 8, and set it to "No Cap". Backblaze charges 1 cent for each GB beyond three times the stored size, so the download should cost little or nothing.
6. In the left menu, click "Application Keys". Under "Master Application Key", click "Generate New Master Application Key", then "Yes! Generate Master Key". The page shows the keyID and the applicationKey only this once, so leave it open. If you lose them, make new ones in the same way.
7. In Terminal, run the line below. It asks for the keyID and the applicationKey, in either order, and then for the secret encryption key. Nothing appears while you type or paste them: the command only says how many characters it got of the first two. You may type the secret encryption key all in small letters. Type the other two exactly as the page shows them. The command names each compressed archive as it goes, and ends with "All compressed archives are restored" only if none is missing. If one compressed archive fails, it goes on with the others and names the failed ones at the end. If it names such a compressed archive, or stops, first put right what the message shows, such as a lost network or a full disk. Then run the same line again: it does only the compressed archives that aren't whole yet. If Backblaze refuses the keyID and the applicationKey, it says so and asks for both again. If it refuses them a second time, make new ones as in step 6. If it says that this isn't a secret encryption key, type that key again, because there is a typing mistake in it. Do this as often as each message shows something that you can put right. If you can't put it right, or the same failure comes back after you did, give the message to an agent before you do step 8, because after step 8 a new try needs a new master key. If no agent can help on the same day, or the agent can't get the last compressed archives either, do step 8 without them.  
cd \~/NN && uv run python -m nn.operations.maintenance.records\_cloud\_copy restore\_all --to \~/NN\_records\_from\_ned-box
8. At Backblaze, also if you gave up: set the cap for downloads back to the value that you noted in step 5. Generate a new master key as in step 6 and don't save it, because that makes the one you used invalid. Sign out.

The compressed archives are now in \~/NN\_records\_from\_ned-box, in the same folders as on the old Mac. Section 7 of [file\_restore\_\_runbook](./file_restore__runbook.md), in \~/NN/src/nn/operations/maintenance/docs, says how to take a record out of a compressed archive.

## Gotchas

None recorded yet.
