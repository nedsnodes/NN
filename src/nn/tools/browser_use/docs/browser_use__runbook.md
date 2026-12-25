Parent: tools\_\_AA (Drive only) · Exports To: src/nn/tools/browser\_use/docs/browser\_use\_\_runbook.md · Owner: tools\_manager · Status: #raw · #edit · #last\_edit: 2026-12-23T21:47Z · #last\_fast\_review: pending · #last\_full\_review: pending

Related: [github\_accounts\_and\_tokens\_\_HLD](../../../identity_and_security/docs/github_accounts_and_tokens__HLD.md) §7

---

When to read this: before you open a web page or drive a browser for NN work, such as a sign-in page, a GitHub settings page or the Claude extension's browser tools.

Who does it: any agent with a Claude Code session on the Mac or on ned-box; both reach Brave on the Mac through the Claude account. Only one session drives Brave at a time, since every connected session shares the same browser and its sign-ins. The user does every sign-in, account check and Brave restart. nn-leader keeps this runbook current. It overrides the chrome-browser skill wherever that skill assumes Chrome. "Ask the user" below means a message to nn-leader (SendMessage; agy posts on the scratchpad), unless you are already talking to the user.

Done when: the page is open in Brave and driven by your own Claude Code session, the user has done any sign-in it needed, and no secret from it is in your transcript.

The account rule: two things must share one Claude account, Brave's Claude extension and Claude Code (the CLI you run in). Today that is the user's personal account. The Claude desktop app doesn't matter: it can be on any account, or not running. To switch accounts, switch both together (Switching the Claude Account below).

## Steps

1. Use Brave on the Mac (/Applications/Brave Browser.app), never Chrome. Why: the user signed Brave's Claude extension in for agents; Chrome is not set up for them.
2. Only when you open a page by hand for the user to look at or sign in to (not one you will drive), name Brave, on the Mac: `open -a "Brave Browser" URL`. Why: Brave isn't the default browser, so a bare `open URL` opens the page in the default browser instead. Pages you drive open in step 4.
3. Before you drive Brave, check that Claude Code runs on the same claude.ai account as the extension. On the machine your Claude Code session runs on (Mac or ned-box), run `python3 -c "import json,os;print(json.load(open(os.path.expanduser('~/.claude.json')))['oauthAccount']['organizationName'])"`. It must print the personal account's organization, which is the user's email followed by "'s Organization"; the nonprofit account prints the nonprofit's own name instead. If it names a different account, stop and tell nn-leader. Why: the extension reaches only sessions on the account it is signed in to.
4. Connect before you open anything. Turn the browser tools on: start an interactive session with claude --chrome (or run /chrome in it); a headless run needs claude -p --chrome --allowedTools 'mcp\_\_claude-in-chrome\_\_\*'. Call tabs\_context\_mcp (the browser tools' names start with mcp\_\_claude-in-chrome\_\_ even in Brave, because Brave runs the same extension). If it says the extension is not connected, ask the user to check which account Brave's Claude extension is signed in to (it must match step 3; if not, they follow Switching the Claude Account below), then to restart Brave; then call tabs\_context\_mcp again. Once connected, call list\_connected\_browsers; if it shows more than one browser, run select\_browser to pick Brave, and tell nn-leader which other browser is signed in to the account. Only then open the page in a new tab. Why: the tools reach whichever browser's extension is signed in to Claude Code's account, so a wrong account, or a second browser on it, sends your clicks to the wrong place.
5. Leave sign-ins to the user. When a page asks for a password, a two-factor check, a re-authentication (such as GitHub's sudo mode) or a CAPTCHA, stop and ask the user to do it; wait until they say it's done, then call tabs\_context\_mcp to see where the page is before you go on. Never type a password or solve a CAPTCHA. While a page shows a secret (a new token, a key, a recovery code), take no screenshot and read no page text: ask the user to copy it into the install script that the task's own runbook names (if none names one, ask nn-leader which script), and to tell you when it is stored and the page is closed. Why: whatever an agent reads ends up in its transcript.
6. The first time you use a site, the user must allow it once in the extension. If the extension asks for that permission, ask the user. Why: agents can't grant a site permission themselves.
7. When you finish, close every tab you opened, including the empty starting tab that tabs\_context\_mcp leaves when it creates one. Why: the next session shares the same browser.

## Switching the Claude Account

The user may move agents to a different claude.ai account (for example, their nonprofit account). Switch the extension and Claude Code together; the desktop app needs no change. The user does these steps, on the Mac:

1. In Brave, sign the Claude extension out, then sign it in with the new account.
2. Sign Claude Code in with the same account: run /login in each Claude Code session (Mac or ned-box) that drives Brave.
3. Quit and restart Brave.
4. Run the check in step 3 above. It must now name the new account.

Then update step 3 above, so that it names the new account.

## Gotchas

- The browser tools are named claude-in-chrome but drive Brave. Don't open Chrome to match the name.
- "Extension not connected" came from the extension's account, not from the Claude desktop app or its native-messaging manifest: fix the account (step 4 and Switching the Claude Account), and leave the manifest alone.
