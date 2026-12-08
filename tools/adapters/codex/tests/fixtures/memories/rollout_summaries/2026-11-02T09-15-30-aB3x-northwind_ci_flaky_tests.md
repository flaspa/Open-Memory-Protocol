thread_id: 019aa000-0000-7000-8000-000000000001
updated_at: 2026-11-02T10:02:11+00:00
rollout_path: /synthetic/sessions/2026/11/02/rollout-fixture-1.jsonl
cwd: /work/northwind
git_branch: fix/ci-ports

# Flaky integration tests in northwind CI

The integration tests failed intermittently because two parallel jobs bound the same port.

- Root cause: a fixed port in the test harness.
- Fix: allocate a free port per job.
- Outcome: 40 consecutive green runs after the change.
