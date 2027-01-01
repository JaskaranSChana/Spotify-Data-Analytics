# Learn to build with AI without becoming dependent on it

## A development loop for this project

1. Describe the user problem in one sentence. Example: "A listener should see their busiest weekday, with minutes and event counts clearly labeled."
2. Read the existing functions that deal with the task. Ask AI to explain them, not rewrite everything.
3. Plan the change. Ask for the smallest viable patch and the edge cases first.
4. Create a branch. Implement a small change or request a narrowly scoped AI patch.
5. Read the diff (`git diff`) and explain each change in your own words. Reject code you cannot justify.
6. Write a separate test with expected answers computed manually. Run `python -m unittest discover -s tests -v`.
7. Run the app, try normal and invalid inputs, then commit a specific message. Merge only tested work.

Avoid pasting private history, credentials, secrets or tokens into an AI chat. Share synthetic examples and redacted errors.

## VS Code tools

GitHub Copilot Chat is an optional editor assistant. Sign in with your GitHub account, open the Chat panel and choose an available mode (if Agent is not available in your plan or settings, use ordinary chat). Agent mode may make multiple edits and propose terminal commands: review the diff and commands before approving them. See https://docs.github.com/en/copilot/how-tos/copilot-in-your-ide/use-copilot-agents/use-agent-mode?tool=vscode.

Use ChatGPT as a second reviewer, tutor or product designer. Ask it to critique the concept, explain pandas, design tests, or debug a specific stack trace; avoid giving multiple assistants the same write task at once.

## Copyable prompts

### Learn the code

> Read `analytics.py`. Explain `normalize_frame` in beginner-friendly terms. For every transformation, show a tiny example with three fake rows. Do not modify the code. Ask me to predict the result before explaining the answer.

### Plan a feature

> I want to add a comparison between two date ranges. Review the existing app and analytics modules. Propose a minimal architecture, metric definitions, UI layout, edge cases, and tests. Do not implement until I approve the plan.

### Make a well-scoped change

> Implement just the period comparison analytics function in `analytics.py` and its unit tests. Keep the UI unchanged. Handle zero-duration data, unequal ranges, and zero denominators. Use known input and output examples. Run the tests and explain the diff.

### Code review

> Review my changes for data leakage, numerical correctness, missing-field handling, empty filters, time zones, duplicate counting, accessibility, and maintainability. Do not add features. List concerns with file names and line numbers, and recommend minimal fixes.

### Interview practice

> Act as a data-science internship interviewer. Ask me one question at a time about my Soundprint code, focusing on data parsing, groupby, time-series resampling, missing values, sessionization, and testing. After each answer, help me improve my explanation.

## Five hands-on challenges (do these yourself first)

1. Change the demo generator to make one artist more popular during summer. Predict the effect on the chart before running it.
2. Add average event duration in minutes to the overview. Test with three records of known duration.
3. Create a "weekday vs weekend" chart; define its denominator clearly and write a test. Total minutes across five weekdays naturally differ from those across two weekend days, so consider minutes per calendar day.
4. Add a selected-period comparison with date-window coverage checks. Explain what happens when the baseline is zero.
5. Use an actual anonymized, locally loaded export to identify a real observation. Write a short case study in the README with methodology and limitations; do not publish private rows.

## Suggested weekly rhythm

- 20 minutes: learn one concept (pandas, SQL, Git, testing, or statistics).
- 35 minutes: implement a small feature manually or with AI hints.
- 15 minutes: review, test, commit and summarize what you learned.

AI can speed implementation, but your strongest portfolio stories are decisions you made and can explain: metric definitions, privacy choices, data quality, debugging and tradeoffs.
