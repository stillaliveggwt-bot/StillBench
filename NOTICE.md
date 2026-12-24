# What the MIT license does not cover

The MIT license covers the benchmark's own code, rules and reports. It does not cover material from the 25 projects the bugs come from:

- `exam/**/patch.diff`, `exam/**/commands.jsonl` and the logs in `exam/**/check-*.tar.gz` contain parts of those projects' source code, tests and output.
- `TASKS.json` and `tasks/**/task.json` contain issue titles and test names.

That material stays under each project's own license. `TASKS.json` names every repository, issue, pull request and commit.

# Left out or changed in this copy

- **Issue texts, the projects' test files and the real fixes** are not copied. Get them from the linked pull requests. The hashes in `TASKS.json` are of the full originals, so they do not match the shorter `task.json` files here.
- **Full model event logs** are not included, because they mix the answers with details of the author's computer and accounts. The commands each model ran, their output, the final reply and the patch are included.
- **`result.json` of each answer** has fewer fields: folder names, quota readings and account labels are removed.
- **`harness/codex_model.json`** is a file from OpenAI's Codex, so it is not redistributed.
- **The account-switching code** added after run 77 (`accounts.py`, its tests, and the changed `exam_run.py`) is not included, because it works directly with login files. `harness/` is the version locked before the first run. The switch itself is disclosed in the report.
- **A Windows user name** was replaced by `USER` in `harness/exam.py`, `harness/computer.py` and `selection/build_tasks.py`, so these do not match their hashes in `HARNESS.sha256`.
- **Email addresses** in the output of the models' commands were replaced by `[email removed]` in 36 `commands.jsonl` files. Addresses that are part of a test name or of a patch were left as they are.
- `neon_recount/manifest.json` uses relative paths instead of full ones.
