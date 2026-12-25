Parent: [tools\_\_AA](../../tools__AA.md) · Exports To: src/nn/tools/browser\_use/docs/browser\_use\_\_runbook.md · Owner: tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-25T09:12Z · #last\_fast\_review: 2026-12-25T09:13Z · #last\_full\_review: pending

Related: [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) §7

---

When to read this: before you open a web page or drive a browser for NN work, such as a sign-in page, a GitHub settings page or the Claude extension's browser tools.

Who does it: any agent with a Claude Code session on the Mac or on ned-box; both reach Brave on the Mac through the Claude account. Only one session drives Brave at a time, since every connected session shares the same browser and its sign-ins. There is no lock: before you open anything, look at the tabs that tabs\_context\_mcp lists. If another agent seems to be at work there, ask nn-leader who it is, and wait. The user does every sign-in, account check and Brave restart. tools\_manager keeps this runbook current. It overrides the chrome-browser skill wherever that skill assumes Chrome. "Ask the user" below means a message to nn-leader (SendMessage; agy posts on the scratchpad), unless you are already talking to the user.

Done when: the page is open in Brave and driven by your own Claude Code session, the user has done any sign-in it needed, and no secret from it is in your transcript.

The account rule: two things must share one Claude account, Brave's Claude extension and Claude Code (the CLI you run in). Today that is the user's personal account. The Claude desktop app doesn't matter: it can be on any account, or not running. To switch accounts, switch both together (Switching the Claude Account below).

## Steps

1. Use Brave on the Mac (/Applications/Brave Browser.app), not Chrome. Chrome is all right now and then (the user, 2026-12-24: "It's ok if we use chrome occasionally"), for example when Brave can't be connected, but tell the user first, so that you don't both use it at once. Why: Chrome is the browser the user works in, and an agent there takes over their cursor (the user, 2026-12-24: "I'd prefer is agents use anything but my active browser as they steal my cursor and we fight each other"). Chrome also has the Claude extension, so check that the browser tools are connected to Brave (step 4) before you drive anything. If they reach only Chrome, ask the user to connect Brave. If that doesn't work, tell the user that you will use Chrome this time and wait for their answer, then select Chrome in step 4 instead of Brave, and follow the other steps as written.
2. Only when you open a page by hand for the user to look at or sign in to (not one you will drive), name Brave, on the Mac: `open -a "Brave Browser" URL`. Why: Brave isn't the default browser, so a bare `open URL` opens the page in the default browser instead. Pages you drive open in step 4.
3. If Brave isn't in the list that step 4 gives you, its extension is probably on a different claude.ai account from your Claude Code session. Ask the user to compare the two: the account that Brave's Claude extension shows, and the one your session uses, which they see by typing /status in your session. The Claude desktop app's account menu doesn't show it, since the app can be on another account. Don't read the account from \~/.claude.json yourself, because Claude Code's auto mode blocks that. If Brave is in the list, the accounts match and there is nothing to check. Why: the extension reaches only sessions on the account it is signed in to.
4. Connect before you open anything. Turn the browser tools on: start an interactive session with claude --chrome (or run /chrome in it; if you can't do either in your own session, ask the user to); a headless run needs claude -p --chrome --allowedTools 'mcp\_\_claude-in-chrome\_\_\*'. The browser tools' names start with mcp\_\_claude-in-chrome\_\_ even in Brave, because Brave runs the same extension. A hook stops your session's first call to them once, to point you to this page; make the call again. Call list\_connected\_browsers before any other browser tool. It doesn't say which browser an entry is, and the name it shows can change, so go by deviceId. The IDs we know are in \~/.config/nn-agents/browser\_use.json on your machine: user\_chrome\_device\_id, and brave\_device\_id once it is recorded. If the list has an ID that isn't in that file, find out which browser it is: ask the user to quit Brave, call list\_connected\_browsers, ask them to open Brave again, and call it once more. The ID that went away and came back is Brave's. Record it as brave\_device\_id in the file on your machine, and send it to nn-leader for the other machine's file. If the list is empty or has only Chrome, Brave isn't connected: ask the user to compare the accounts (step 3) and then to restart Brave, and call list\_connected\_browsers again. If Brave is still missing, don't ask again: step 1 says what to do. If the list has more than one browser, run select\_browser with Brave's deviceId. Only then call tabs\_context\_mcp and open the page in a new tab. Why: the tools reach whichever browser's extension is signed in to Claude Code's account, so a wrong account, or a second browser on it, sends your clicks to the wrong place.
5. Leave sign-ins to the user. When a page asks for a password, a two-factor check, a re-authentication (such as GitHub's sudo mode) or a CAPTCHA, stop and ask the user to do it; wait until they say it's done, then call tabs\_context\_mcp to see where the page is before you go on. Never type a password or solve a CAPTCHA. While a page shows a secret (a new token, a key, a recovery code), take no screenshot and read no page text: ask the user to copy it into the install script that the task's own runbook names (if none names one, ask nn-leader which script), and to tell you when it is stored and the page is closed. Why: whatever an agent reads ends up in its transcript. If you have already read a secret, tell the user at once, so that they can replace it.
6. The first time you use a site, the user must allow it once in the extension. If the extension asks for that permission, ask the user. Why: agents can't grant a site permission themselves.
7. When you finish, close every tab you opened, including the empty starting tab that tabs\_context\_mcp leaves when it creates one. Why: the next session shares the same browser.

## Switching the Claude Account

The user may move agents to a different claude.ai account (for example, their nonprofit account). Switch the extension and Claude Code together; the desktop app needs no change. The user does these steps, on the Mac:

1. In Brave, sign the Claude extension out, then sign it in with the new account.
2. Sign Claude Code in with the same account: run /login in each Claude Code session (Mac or ned-box) that drives Brave.
3. Quit and restart Brave.
4. Tell the agent that needs the browser, or nn-leader. That agent calls list\_connected\_browsers. Brave must be in the list. A new sign-in may give Brave a new deviceId; if so, the agent updates brave\_device\_id on its machine and sends it to nn-leader for the other one.

Then the agent updates the account rule at the top of this runbook, if it still names the old account.

## Gotchas

- The browser tools are named claude-in-chrome but drive Brave. Don't open Chrome to match the name.
- "Extension not connected" usually means that Brave is closed or that its extension is on another account. It doesn't come from the Claude desktop app or its native-messaging manifest: open Brave, then check the account (step 3 and Switching the Claude Account), and leave the manifest alone.
