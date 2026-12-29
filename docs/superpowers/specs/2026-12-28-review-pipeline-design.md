# Review pipeline

Stands apart from the numbered build chunks. How to use it: `agent_docs/pipeline.md`.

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
- Three rounds at most. A review can always find something more, so the fixes of the last round are handed over as a draft pull request.
- Unit tests and scenarios run beside each other, which their databases allow.
- A failing test is tried on the base before it counts against the change.
- A reviewer that is not available is skipped for that round and the pipeline goes on (owner, 2026-12-28). It never counts as "no findings": the pull request names the review that is missing. When neither is available the pipeline stops. (Was: any missing review stops it. In the second run Astra's usage limit held everything up for 35 minutes.)
