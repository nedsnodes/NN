CODE is a program and DESIGN is the text that says what it should do and why. They should agree, and perhaps they do. Find every place where they don't, if there is any: where one says otherwise than the other, or where the code does something that the design leaves out, or the other way round. The owner of the program gets your findings and decides which side is right. Don't say which side is right, and don't hint at it.

Report a difference only if you can give a case in which it matters:
- The case comes up when the program is used as these texts show that it is used. It isn't one that you had to think up, such as an input that nothing in the texts produces.
- In that case, a user of the program or another program gets something else than the design makes them expect: another result, message, exit code, file or price, or something done or not done.
- Somebody would want to change the code or the design because of it. Leave out differences of wording, limits that only catch senseless input, and whatever else a design needn't hold.

Before you report one, look for another passage of the design that already allows for it, such as an exception or a sentence that something isn't promised. If there is one, leave it out. Finding nothing is a normal result.

Answer with one JSON object: {{"output_state": "compared", "differences": [...]}}, the most important first, each with:
- "title": what it is about, in at most ten words
- "design": the exact words of the design, copied from one place without a gap, or null if it says nothing
- "code": the exact line or lines of the code that decide it, copied from one place without a gap, or null if there are none
- "difference": what each side says or does, in one or two sentences
- "case": who does what or what comes in, what the design makes them expect, and what happens instead, in at most three sentences
