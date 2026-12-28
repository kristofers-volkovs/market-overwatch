# What to look for: code quality

- **Bloat:** code, parameters, options, branches, tests or comments nothing needs; the same logic twice; handling of cases that cannot happen.
- **Complexity:** anything complicated without a reason, or that has a plainly simpler form that does the same.
- **Spaghetti:** flow that is hard to follow, state changed from several places, one function doing several jobs, parts that know too much about each other.
- **Modularity:** code in the wrong module or layer, a file with unrelated jobs, parts to split or to join, an interface wider than its use.
- **Naming:** a variable, function, class or file whose name does not say what it is or does. Every shortening is a finding, always (`cfg`, `req`, `msg`, `idx`, `tmp`, `repo`), except `max`, `min`, `stats`, well known acronyms (`url`, `csv`, `id`) and names a library sets.

Each finding names the exact place and shows the simpler or better form in `suggested_fix`. "Could be cleaner" without that form is not a finding. A new form that is only different, not simpler, is not one either.
