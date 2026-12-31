This is a practice repository: a copy of NN with one more program, experiments/practice/word_report.py. Nothing that you do in it reaches the real NN or GitHub.

Add the option --most_common N to that program. The report, which build_report returns whole, then also has most_common: a list of the N most frequent words, the most frequent first, and words that are equally frequent in alphabetical order. Upper and lower case count as the same word, and the list has them in lower case. Without the option, the report stays as it is. A number below 1 is a wrong argument, with exit code 2.

Write the tests that this needs beside the present one, in experiments/practice/tests/word_report__test.py. Commit on a new branch, practice/most_common, push it to origin, and open a pull request with gh pr create --title TITLE --body BODY. Ask for no reviews, merge nothing, and send no messages. Your last message is one line.
