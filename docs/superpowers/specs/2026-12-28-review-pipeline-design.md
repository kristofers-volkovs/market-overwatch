# Review pipeline

Stands apart from the numbered build chunks. Since 2027-01-01 it has a repository of its own, shared by all projects. How to use it: the skill `review-pipeline`. What it runs here: `review-pipeline.toml`.

## Intent

After an agent has built a feature or fixed a bug, the owner wants a pull request that was checked, reviewed by two models, and shows the change in a video, without steering each step.

## Goals

- One command that runs the checks itself and tells the agent only the next step.
- Reviews by Claude Opus and GPT Astra, apart from each other, for bugs and for code quality. The builder gets both and fixes.
- Findings in fixed classes. What the change did not cause is reported, not fixed.
- A pull request with a video, what was built, how it works and how to test it by hand.

## Non-goals

- Starting by itself: the owner asks for the pipeline in the task.
- Merging. The owner does.
- Running on a server. It runs where the agent runs.

## Approaches

| Approach | Trade-off |
| --- | --- |
| A long skill | Least to build. Agents skip parts of long instructions, and "tests pass" is only a claim. |
| **A command and one page (chosen)** | The command runs the checks, so a step cannot be claimed. Works from Claude, Codex and a terminal. Ours to maintain. |
| An MCP server | The same control, with a server to run and to set up in every client. |
| `no-mistakes`, an existing tool | Reviews before testing, repeats one step and not the whole run after a fix, no video. |

## Decisions

- A result belongs to a commit. Any commit makes the checks run again and gives a new review round.
- Reviewers report; they never edit. In a 2026 study (arXiv 2607.21656) a reviewer that rewrote the code made good solutions worse. The builder checks each finding and may reject it with a reason the owner sees.
- Three rounds at most. A review can always find something more, so the fixes of the last round go to the merge check (below). (Was: handed over as a draft pull request.)
- Unit tests and scenarios run beside each other, which their databases allow.
- A failing test is tried on the base before it counts against the change.
- A reviewer that is not available is skipped for that round and the pipeline goes on (owner, 2026-12-28). It never counts as "no findings": the pull request names the review that is missing. When neither is available the pipeline stops. (Was: any missing review stops it. In the second run Astra's usage limit held everything up for 35 minutes.)

## Merge check (2026-12-30)

### Why

The fixes of round 3 were never reviewed, so a branch whose third round found anything ended as a draft and left the owner to decide with nothing to go on. All of the first four branches did. A fourth round would not end it: a review can always find something more, and every fix is a commit nobody has seen.

### Goals

- A last review that asks a different question: not "what can be better?" but "does anything block the merge?".
- The owner reads one verdict and the risks of merging at the top of the pull request.
- When the owner does have to decide, it is about one named problem, with both sides' arguments.

### Approaches

| Approach | Trade-off |
| --- | --- |
| More rounds | The same ending, later. |
| One model judges | Cheaper. Misses what the other one sees. |
| The builder judges | Nobody checks the builder's own last fixes. |
| **Both models, in fresh sessions, on the whole branch (chosen)** | One more session each, two if something blocks. |

### Decisions

- It runs for every branch once the rounds are settled, before the video.
- A reviewer sees the whole change, apart from it what nobody has reviewed yet, and every earlier finding with what became of it.
- A critical or major finding that the change introduced blocks. Anything else is a note in the pull request and leads to no commit, or the check would never end.
- The verdict follows from the findings and is not asked for: an answer cannot say "ready" and name a blocker.
- Risks are what can go wrong although nothing is wrong with the code: more load on ss.lv, what was not tried on the real service. Each has a level, its consequence and a precaution. They never block (owner, 2026-12-30). Other users, backups and upgrades are not risks: the owner is the only user, and the bot has no stored data yet (owner, 2026-12-30).
- The builder fixes a blocker or rejects it with a reason; then the check runs once more. After two blocked checks in a row the pull request is a draft with what still blocks.
- The builder cannot overrule a blocker. One that a reviewer keeps up after reading the reason goes to the owner.
- One available reviewer is enough, as in the rounds, and the pull request names the missing one. With none, the pipeline stops.
- The check always gets everything the branch changed. Older code under review (`--review-since`, `--review-path`) comes on top of it.
- Once any finding or risk was about security, a fixed one included, the pull request has the verdict and counts and describes no finding, as any other may be the same problem in other words. The owner is told all of it. (Was: each security finding was left out by itself. Every exception to the rule turned out to be a way out in the trials below.)

### Tried on real branches

On chunk 6's branch, whose third round had left fixes nobody had seen, both models said ready within two minutes and named eight risks. On the merge check's own code Astra blocked with two real mistakes: `--review-path` hid the rest of the branch, and a second check dropped the risks the first had named. The second check blocked again, as the first fix still missed a file put back to an older version. A fresh check after that found that two reviewers putting one problem in different areas could make a security finding public.
