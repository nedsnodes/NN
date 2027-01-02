Owner: user\_experience\_manager

Parent: [test\_systems\_\_AA](../test_systems__AA.md) · #zero\_context

---

# How to check by program that a screen can be used

For whoever tests a web page or web app. A program works the screen and looks after each step whether a person could go on: whether everything that they need is in sight, uncovered and large enough. This finds faults that a test of single functions doesn't, such as a button that works but lies under the on-screen keyboard.

## Name the key elements first

No standard and no free tool that we found says which elements matter on your screen, so write it down. For each state of the screen, list what the person needs, the most important first. If two states overlap, as when a menu opens while somebody writes, the one on top counts. An example:

| **State** | **Must be in sight, the most important first** |
| --- | --- |
| Reading | the lines at the place where one reads; the menu bar |
| Writing in a field | the field; its button to send; the message that it answers |
| Searching in the page | the search field; the place found, if there is one; the buttons for next and close |
| A menu open | all its entries, or a way to scroll to them |

Set a height of the window from which there is room for all; in our trial it was 500 pixels. From there on, each must be in sight. In a lower window, as above a phone's on-screen keyboard, the first one must always be in sight, and it is a fault if a later one shows while an earlier one doesn't. Keep the table as data that the program reads, with a selector for each element, and a function that says which state the screen is in.

## What a program can check in every state

| **Rule** | **How** |
| --- | --- |
| In sight | The element's box lies within the visible part of the window; of a long text, the line that matters. Take that part from visualViewport, with its offsetTop and offsetLeft, because an on-screen keyboard may cover the window without making it smaller |
| Not covered | document.elementFromPoint gives the element itself or something in it, at each of several points spread over it. It misses a cover that lets clicks through |
| Not cut off | Its box also lies within each box around it that scrolls or hides what sticks out. The boxes around an element with position: fixed don't count |
| Large enough | What one clicks or taps is at least 24 x 24 CSS pixels, apart from exceptions such as links within a text ([WCAG 2.5.8](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html)). For touch, Google advises Android apps to use [48 x 48 dp](https://support.google.com/accessibility/android/answer/7101858) |
| Readable | Contrast of text at least 4.5 to 1. For large text, from 18 point or from 14 point in bold, 3 to 1 ([WCAG 1.4.3](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html)) |
| Text cursor and focus in sight | The field with the focus and, in a long text, the line with the text cursor are in sight and not covered. WCAG's minimum is less: the focused element isn't [hidden entirely](https://www.w3.org/WAI/WCAG22/Understanding/focus-not-obscured-minimum.html) |
| Nothing jumps | Something changes that the person didn't do, such as another person's edit. The line that was uppermost before it, or the one with the text cursor, is still at the same place in the window |
| The end can be reached | The last line of the page, and of each menu, can be scrolled into the visible part |

## Work the screen at random

Let a program draw steps by lot: type, tap, open, scroll, search, turn the device, and changes that come from somebody else. Check after each step the elements of the present state and the rules for every state. Use a test page with as much on it as people really have.

A browser on a computer shows no on-screen keyboard. Imitate it whenever a field gets the focus, in two ways: make the window lower, and leave the window but replace visualViewport with one that is lower.

- Print the seed from which the steps are drawn, so that the same steps can be played again, and take new seeds for new runs.
- Go on after a fault, or the first one hides the others. Count what has one cause as one fault.
- Play a fault again with fewer and fewer steps, as long as the same rule fails for the same element. The cause is easier to find with three steps and a picture than with fifty steps.
- Look a second time after about a second, and report only what is still wrong, because something may still be moving. So faults that last less than that are missed.
- Scroll as a person does. Scrolling by script sends no wheel or touch events, and if the page listens for them, that leads to false alarms.
- What stands in the text, such as the line with the cursor, needn't be in sight after the person has scrolled away from it, until they type or tap there again. Fields and buttons outside the text must.

## Find what the phone itself does wrong

A phone's own system decides when your page hears of a tap, when the keyboard opens and where the cursor goes, and an emulated browser doesn't show that. Two small programs find such faults on a real phone or in its maker's simulator:

- A judge: a script of about 50 lines that can be put into any page. It listens to the browser's events and notes each one that breaks a rule. Ours has four: a mouse press belongs to a tap that has just ended at its place; the text gets the focus only from such a tap; the keyboard opens only from such a tap; if the tap hit a word, the next letter lands in that word.
- A player: a program that plays random taps, double taps, letters, waits and scrolls with the phone's own test tools. When a series breaks a rule, it takes out steps as long as the series still breaks one.

How to use them:

- Plant a fault for each rule first, and see that the judge notices it. Only then does a quiet run say anything.
- End each series with a wait and a scroll: an iPhone can hold a press back until the next finger comes, and the fault shows only then.
- Play the smallest case several times on an almost empty page without your app, and then in your app. If it also breaks the rule on the empty page, your code isn't needed for the fault, and your app can only guard against it. If it never does, look in your code.

## Ready-made tools

- [Playwright](https://playwright.dev/docs/actionability) works the browser. Before a click it checks that the element gets the click, but at one point only. toBeInViewport doesn't notice a cover, and is content with any visible part unless you set ratio to 1.
- [axe-core](https://github.com/dequelabs/axe-core) checks contrast and, if you turn on the rule target-size, the size of what one clicks. What it lists as incomplete, such as text over a picture, it couldn't judge.
- [Bombadil](https://github.com/antithesishq/bombadil) works a web page at random and checks rules that you write. We haven't tried it.
- For "not covered", "not cut off" and "nothing jumps" we found no maintained tool, and wrote about a hundred lines ourselves.

## What it finds, and what it doesn't

We tried this on old versions of one web app with 12 known faults, written down beforehand. It found 7: 4 in 12 runs of 50 steps for each version, with a device drawn for each run, and 3 more when most of the faults got 8 more such runs on the device that had them. We then did all these runs again, the 8 more included, with other random steps, and they found only 4 of the 12. So chance decides much of it: a run without faults proves little, and every fault that is found, even if several runs find it, needs a fixed test of its own. It also found faults in newer versions that we hadn't known; in one of them the whole app left the screen. It missed others because its test page was too tidy, for example without long threads of replies. That is one app, and we wrote both the rules and the app.

It missed:

- a bar of buttons too wide for the phone, because our rules let pass what one can scroll to;
- an empty strip, because nothing was covered;
- a text cursor that left its field, because the program took the state from the screen, and the rules for writing no longer applied. Working out the expected state from the steps should show it, but we haven't tried that;
- buttons that were hidden while somebody wrote, because our table put them last;
- a fault that needed far more content than the test page had.

So let somebody, a person or an AI model, also look at a picture of each state in the table, with and without the keyboard. On a real phone and tablet, try what the phone's own system does: its keyboard, selecting text and swiping. Whether the right elements are in the table is for people to say.
