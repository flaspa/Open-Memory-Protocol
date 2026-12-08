# Task Group: northwind service maintenance

scope: Recurring maintenance work on the fictional northwind service.
applies_to: cwd=/work/northwind; reuse_rule=same repository only

## Task 1: Stabilise the integration suite

### rollout_summary_files

- rollout_summaries/2026-11-02T09-15-30-aB3x-northwind_ci_flaky_tests.md (cwd=/work/northwind, updated_at=2026-11-02T10:02:11+00:00, thread_id=019aa000-0000-7000-8000-000000000001)

### keywords

- ci, integration, port collision

## User preferences

- Wants the root cause stated before the fix. [Task 1]

## Reusable knowledge

- The integration suite binds a fixed port; parallel jobs need distinct ports. [Task 1]

## Failures and how to do differently

- Retrying the job hid the problem for a week; inspect the port binding first. [Task 1]
