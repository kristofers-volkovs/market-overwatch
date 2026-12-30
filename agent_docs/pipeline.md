# Review pipeline

From finished code to a pull request the owner can review. The owner asks for it in the task ("then follow the pipeline"). You built the change, so you are the **builder**: you fix, decide and commit. The pipeline runs everything else and ends each time with `NEXT:`, what to do now, or `DONE:`.

## Use

Work on a branch of its own, commit, then once per branch:

```bash
uv run python -m pipeline start --video scenarios/test_overwatch.py::test_overwatch_target
```

`--video` is the scenario that shows the change; write or extend one if none does. A bug fix adds `--fixes-bug`: the same scenario is also recorded on the base, where it has to fail. A change with nothing to see takes `--no-video '<reason>'` instead. To review code that is on the base already, give `--review-since <commit>` and, for each part of it, `--review-path <path>`.

Then run `make review-pipeline`, do what `NEXT:` says, and repeat until `DONE:`. A round of reviews or a merge check takes 5 to 20 minutes: run it in the background. Leave the files alone until it ends: a change while it runs voids the results. Do not run `make test` or `make scenarios` beside it.

## Steps

| Step | What runs |
| --- | --- |
| 1. Linters | `make lint` |
| 2. Unit tests | `tests/`, beside step 3 |
| 3. Scenarios | `tests/scenarios/` and `scenarios/` |
| 4. Reviews | Claude Opus and GPT Astra, in fresh sessions that see neither each other nor you |
| 5. Merge check | the same two, fresh again: does anything block the merge, and what are its risks? |
| 6. Video | the scenario, slowed down, with titles |
| 7. Pull request | pushed and opened, or updated |

A test that fails on the base with the same message does not stop the pipeline; the pull request lists it. Results belong to one commit: after any commit steps 1 to 3 run again and a new round reviews what changed. In round 1 each reviewer has a session for bugs and one for code quality; a later round has one session each, for the fixes only. After round 3 there are no more rounds; the merge check sees its fixes.

A reviewer that gives no usable review in two attempts, for example because its usage limit is reached, is skipped for that round: the pipeline prints `SKIPPED:` and goes on with the other one, in a merge check too. The pull request names the missing review; tell the owner too. The next round asks both again, about what changed since. Only when neither reviewer did a part of the round does the pipeline stop: a change nobody reviewed gets no pull request. Run `make review-pipeline` again later; reviews that were given are kept.

## Deciding on findings

`findings.md` in the round's directory has them all. Check each against the code: a reviewer can be wrong. Then fill in `decisions.json`:

| Verdict | When | Reason |
| --- | --- | --- |
| `fixed` | right, and this change introduced it | optional |
| `rejected` | wrong, or the fix would make the code worse | why; it goes in the pull request |
| `duplicate` | another finding says the same, of this round or an earlier one | that finding's id; it is not a duplicate itself |
| `pre-existing` | right, but there before this change | needed if the reviewer said `introduced` |

Do not fix a pre-existing issue; the pull request lists it. Ask the owner instead when it blocks the change. What becomes of a security finding is under "Merge check".

A behaviour that was wrong gets a test that fails without the fix.

## Merge check

Once the rounds are settled, both reviewers get the whole change, apart from it the part nobody has reviewed yet, and every earlier finding with your decision. Each gives a summary, findings and risks.

- **Blocker:** a `critical` or `major` finding that the change introduced. Any other finding is a note in the pull request: do not fix it, a new commit needs a new check.
- **Ready:** no reviewer named a blocker. The pull request is opened as ready, or made ready.
- **Blocked:** decide on the blockers in `merge-check-<n>/decisions.json` with the verdicts above, commit the fixes and nothing else, and run `make review-pipeline`. The checks run again and the reviewers judge your fix or your reason; no round of reviews runs for it. You cannot overrule a blocker yourself. The next check decides with the reviewers that are available; the pull request names a missing one.
- **Blocked twice in a row:** the pull request is a draft with each blocker, your answer to it, and whether a fix came after the last check. The owner decides. Nothing committed after it is reviewed any more: when the owner asks for more work on such a branch, keep `pull_request.md`, remove the output directory and start over.

A commit after a check that passed is new work: it gets a round, if one is left, and a new merge check.

**Risks** are what can go wrong after the merge although nothing is wrong with the code, each with a level (`high`, `medium`, `low`), its consequence and a precaution. They never block. What a blocked check noted, risks and small findings, is kept beside the answers of the next one, which is told not to repeat it. The pull request lists the risks at the top and `make review-pipeline` prints them: tell the owner the verdict and the risks.

**Security:** the repository is public. When any finding or risk of any round or check was about security, a fixed one included, the pull request has only the verdict and counts and describes no finding at all, as another one may be the same problem in other words. `make review-pipeline` prints what the text leaves out, and every security finding of the rounds that was fixed: tell the owner.

## Issue classes

Every finding has all three. Nothing else is accepted.

**Origin:** `introduced` by the change under review, or `pre-existing`: wrong before it too. Everything in the diff under review counts as introduced.

| Severity | Means |
| --- | --- |
| `critical` | crash, data lost or wrong in the database, a security hole |
| `major` | wrong behaviour, or code the next change will likely break on |
| `minor` | right behaviour, worse than it should be: a name, a repeated line, a stale sentence |

| Area | About |
| --- | --- |
| `correctness`, `security`, `data`, `performance` | what the code does |
| `tests`, `documentation` | what is missing or no longer true there |
| `bloat` | code or logic nothing needs |
| `complexity` | complicated without a reason |
| `spaghetti` | tangled flow, one function with several jobs |
| `modularity` | code in the wrong place, parts to split or join |
| `naming` | a name that does not say what it is; any shortening |

What the reviewers look for is in `pipeline/checklists/`. Only they read it. `merge.md` says that the bot has never been in real use and has no stored data: once the owner uses it, change that paragraph, what blocks, and the first start under "Look at".

## Output

`pipeline_output/<branch>/`, ignored by git: `state.json`, `logs/`, `round-<n>/`, `merge-check-<n>/`, `video/` and `pull_request.md`, which you write. Remove the directory to start over.

The video is named after the branch and the scenario, `review-pipeline-overwatch-target.webm`; that of a bug before its fix ends in `-before-fix`. Give the branch a name that says what it changes. The video is attached to the pull request when `gh` may upload files, and stays in `video/` in any case. `gh` needs version 2.99 or later and a login, or `GH_TOKEN` in the environment.
