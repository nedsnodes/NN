Owner: tools_manager

Parent: [tools\_\_AA](../../tools__AA.md)

Read to use: [github\_accounts\_and\_tokens\_\_runbook](../../../identity_and_security/docs/github_accounts_and_tokens__runbook.md)

Read to change: [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) (section 7: how manual work on GitHub can be automated)

---

When to read this: before you open a web page or drive a browser for NN work, such as a sign-in page, a GitHub settings page or the Claude extension's browser tools.

Who does it: any agent with a Claude Code session on the Mac or on ned-box; both reach Brave on the Mac through the Claude account. Only one session drives Brave at a time, since every connected session shares the same browser and its sign-ins. There is no lock: once you are connected to Brave (step 4), and before you open a page, look at the tabs that tabs\_context\_mcp lists. If there are tabs that you didn't open, another agent may be at work: ask nn-leader who it is, and wait until that agent or nn-leader says that it is done. If its session has ended, or nn-leader knows of no agent at work there, leave those tabs alone and work in a new one. The `user` does every sign-in and account check, and restarts Brave or asks you to (Restarting Brave below). tools\_manager keeps this runbook current. It overrides the chrome-browser skill wherever that skill assumes Chrome. "Ask the user" below means a message to nn-leader (SendMessage), unless you are already talking to the user.

Done when: the page is open in Brave (or in Chrome, if the user agreed to that this time) and driven by your own Claude Code session, the user has done any sign-in it needed, and no secret from it is in your transcript.

The account rule: three things must share one Claude account: claude.ai in Brave, Brave's Claude extension, and Claude Code (the CLI you run in). Today that is the user's personal account. The Claude desktop app doesn't matter: it can be on any account, or not running. To switch accounts, switch all three together (Switching the Claude Account below).

## Steps

1. Use Brave on the Mac (/Applications/Brave Browser.app), not Chrome. Chrome is all right now and then, for example when Brave can't be connected, but tell the user first and wait for their answer, so that you don't both use it at once. Why: Chrome is the browser the user works in, and an agent there takes over their cursor. Chrome also has the Claude extension, so check that the browser tools are connected to Brave (step 4) before you drive anything. If they reach only Chrome, ask the user to connect Brave. If that doesn't work, tell the user that you will use Chrome this time and wait for their answer, then drive Chrome: do step 4 only as far as the check. When it finds Chrome, open the page there, and follow steps 5 to 7. If they say no, don't open the page: tell nn-leader that the task waits for Brave.
2. Only when you open a page by hand for the user to look at or sign in to (not one you will drive), name Brave, on the Mac: open -a "Brave Browser" 'URL'. Why: Brave isn't the default browser, so a bare `open URL` opens the page in the default browser instead. Pages you drive open in step 4. The command runs on the Mac. From ned-box, open\_doc\_on\_mac opens a Google Doc in Brave ([tools\_\_list](../../tools__list.md) says how); for any other page, send the user its full URL and ask them to open it in Brave.
3. If step 4 finds that Brave isn't connected, first ask the `user` whether Brave is open. If it isn't, ask them to open it, and do step 4 again. If it is, its extension is probably on a different claude.ai account from your Claude Code session. Ask the user to compare three accounts: the one that claude.ai in Brave is signed in to, the one that Brave's Claude extension shows (Cmd-E in Brave opens its panel), and the one your session uses, which they see by typing /status in your session. All three must be the same. If they aren't, ask the `user` to make them the same, as Switching the Claude Account below says. The Claude desktop app's account menu doesn't show it, since the app can be on another account. Don't read the account from \~/.claude.json yourself, because Claude Code's auto mode blocks that. If Brave is connected, the accounts match and there is nothing to check. Why: the extension reaches only sessions on the account it is signed in to.
4. Connect before you open a page. Turn the browser tools on: start an interactive session with claude --chrome (or run /chrome in it; if you can't do either in your own session, ask the user to); a headless run needs claude -p --chrome --allowedTools 'mcp\_\_claude-in-chrome\_\_\*'. The browser tools' names start with mcp\_\_claude-in-chrome\_\_ even in Brave, because Brave runs the same extension. A hook stops your session's first call to them once, to point you to this page; make the call again. Call list\_connected\_browsers before any other browser tool. If the list has an entry, find out which browser you are connected to, as Which Browser Am I Connected To? below says, because the list doesn't tell you. If the list is empty, or that check finds Chrome, Brave isn't connected: do step 3. If that doesn't help, ask nn-leader whether another session is using Brave, because a restart cuts it off, and wait until it is done. Then ask the `user` to restart Brave and to tell you when it is open, and call list\_connected\_browsers and make the check again. If Brave still isn't connected, don't go round again. If you are connected to Chrome, tell the `user` that you will use Chrome this time, and wait for their answer: if they agree, go on, and if they say no, do as step 1 says. With an empty list, no browser can be used: stop and tell the user. Then call tabs\_context\_mcp. If it lists tabs that you didn't open, do what "Who does it" above says. Then open the page in the empty tab that the check opened, or in a new one if you closed that. Why: the tools reach whichever browser's extension is signed in to Claude Code's account, so a wrong account, or a second browser on it, sends your clicks to the wrong place.
5. Leave sign-ins to the user. When a page asks for a password, a two-factor check, a re-authentication (such as GitHub's sudo mode) or a CAPTCHA, stop and ask the user to do it; wait until they say it's done, then call tabs\_context\_mcp to see where the page is before you go on. Never type a password or solve a CAPTCHA. Stop before any click that will make the page show a secret, such as Create token, and ask the user to do it: the browser tools can give you the new page's content at once. While a page shows a secret (a new token, a key, a recovery code), take no screenshot and read no page text: ask the user to run the install script that the task's own runbook names (if none names one, ask nn-leader which script) and to paste the secret where it asks for it, never into the script's file or a chat, and to tell you when it is stored and the page is closed. Why: whatever an agent reads ends up in its transcript. If you have already read a secret, tell the user at once, so that they can replace it.
6. The first time you use a site, the user must allow it once in the extension. If the extension asks for that permission, ask the user. Why: agents can't grant a site permission themselves.
7. When you finish, or stop early, close every tab you opened, including the empty starting tab that tabs\_context\_mcp leaves when it creates one. Leave a page open while the user still needs it, to sign in or to read, and close it when they say that they are done. Why: the next session shares the same browser.

## Which Browser Am I Connected To?

list\_connected\_browsers doesn't say which browser an entry is. The name that it shows can change, and the deviceId doesn't help either: on the `user`'s Mac, Brave and Chrome have the same one. So look in which browser a new empty tab appears. If the list has more than one entry, pick one with select\_browser, and if it turns out to be Chrome, pick the next, until one is Brave or none is left. The check may open an empty tab in the `user`'s Chrome. That is all right without asking: close it at once.

1. Have the titles of Brave's tabs listed. On the Mac, run osascript -e 'tell application "Brave Browser" to get title of every tab of every window'. From ned-box, ask nn-leader to run it. Don't run it for Chrome: the titles of the `user`'s own tabs would then be in your transcript.
2. Call tabs\_context\_mcp with createIfEmpty set to true. It lists the tabs of the Claude tab group, and opens an empty one if there is none. If it opened no new tab, open an empty one with tabs\_create\_mcp.
3. Have the titles listed again. If there is one more empty tab, you are connected to Brave: use that tab for your page. If not, you are connected to Chrome: close the tab that you opened. If no other entry is left to try, Brave isn't connected, and step 4 above says what to do.

## Restarting Brave

Closing Brave's window doesn't end it. The `user` quits it with Cmd-Q and opens it again. If they ask you to do it from ned-box, pass that on to nn-leader. On the Mac, do it yourself, once nn-leader has said that no other session is using Brave: run osascript -e 'tell application "Brave Browser" to quit', and open -a "Brave Browser" once it has ended.

## Switching the Claude Account

The user may move agents to a different claude.ai account (for example, their nonprofit account). Switch the extension and Claude Code together; the desktop app needs no change. The user does these steps, on the Mac:

1. In Brave, sign in to claude.ai with the new account. Then sign the Claude extension out and in again with the same account: Cmd-E opens its panel.
2. Sign Claude Code in with the same account: run /login in each Claude Code session (Mac or ned-box) that drives Brave.
3. Quit Brave with Cmd-Q, because closing its window doesn't end it, and open it again.
4. Tell the agent that needs the browser, or nn-leader. The agent that needs the browser calls list\_connected\_browsers. It must be connected to Brave (Which Browser Am I Connected To? above).

Then the agent updates the account rule at the top of this runbook, if it still names the old account.

## Gotchas

- The browser tools are named claude-in-chrome in Brave too. Don't open Chrome to match the name, and don't take the name as a sign of which browser you are connected to.
- "Extension not connected" usually means that Brave is closed or that its extension is on another account. It doesn't come from the Claude desktop app or its native-messaging manifest: open Brave, then check the account (step 3 and Switching the Claude Account), and leave the manifest alone.
- file\_upload takes only files in your session's own folders, such as your worktree, and /add-dir isn't available over Remote Control. Copy the file into your worktree's temp/ folder first, and upload it from there.
