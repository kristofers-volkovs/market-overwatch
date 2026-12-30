# What to look for: can it be merged

The reviews are over. Do not look for what could be better: ask whether the owner would regret merging this now. The owner merges on your word.

The owner is the only user of the application and always will be. The bot has not been in real use yet, so there is no stored data and no earlier version in use. Do not raise, as a finding or as a risk, what other users could do, who may use a command, backups, going back to an older version, or what an upgrade does to old data.

**`findings`:** only what you can prove from the code.

- One that the change introduced and that is `critical` or `major` **blocks the merge**. Use these only for harm the owner would meet in normal use: a crash, wrong or lost data, a feature that does not do what the change says, a hole in security, a migration or a start that fails on an empty database.
- Anything smaller is `minor` and blocks nothing. At most five, those that matter most.
- No finding is a good answer. `file` is relative to the repository, `line` is in the file as it is now, `evidence` quotes the code or names the input that goes wrong, `suggested_fix` is concrete.

Look at:

- the fixes made after the reviews: are they right, and did they break anything?
- the parts together: does the change as a whole do what it says?
- the first start: an empty database, the settings it needs, the scheduler with nothing to scan.

**`risks`:** what can go wrong after the merge although nothing is wrong with the code. At most five, the most serious first; none is a good answer. For example more load on ss.lv, behaviour that only a look-alike or a fake was tried on. Not a risk: a finding said again, or what is true of every change.

- `level`: `high` when it is likely, or when what it breaks cannot be repaired; `medium` when it is possible and would be noticed and undone with some work; `low` otherwise.
- `consequence`: what the owner would see.
- `precaution`: what to do before or after the merge, concrete enough to do it.

**`summary`:** one sentence with the reason for the verdict: what blocks, or why nothing does. It is published unless something has the area `security`, so give that area to every finding and risk that is about security.
