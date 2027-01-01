# What to look for: bugs

- **Correctness:** wrong results, unhandled cases, errors swallowed or reported wrongly, race conditions, a task or resource left open.
- **Data:** rows lost, doubled or changed when they must not be; a commit in the wrong place; a migration that does not match the models.
- **Security:** secrets in code or logs, input that reaches SQL, a URL or a file unchecked.
- **Performance:** a query or request per row where one would do, work that blocks the event loop.
- **Tests:** changed behaviour without a test, a test that passes when the code is wrong.
- **Documentation:** `agent_docs/`, `README.md` or `AGENTS.md` says something the code no longer does.
