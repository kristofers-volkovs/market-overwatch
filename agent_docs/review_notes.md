# Review notes

What the review pipeline tells every reviewer about this project.

The owner is the only user of the application and always will be. The bot has not been in real use yet, so there is no stored data and no earlier version in use.

**Do not raise**, as a finding or as a risk:

- what other users could do, or who may use a command
- backups, going back to an older version, or what an upgrade does to old data
- personal data that sellers put in their own ads, such as a phone number, in an error or a log

**Blocks a merge:** harm the owner would meet in normal use. Here that is also a migration or a start that fails on an empty database.

**Look at:**

- rows lost, doubled or changed when they must not be; a commit in the wrong place; a migration that does not match the models
- a query or request per row where one would do, work that blocks the event loop
- the first start: an empty database, the settings it needs, the scheduler with nothing to scan

**Risks** worth naming are for example more load on ss.lv, and behaviour that only the look-alike of Discord or the fake ss.lv was tried on.

Once the owner uses the bot, change the second paragraph, the list of what not to raise, and what blocks.
