# Parallel direct-SMTP sender

Emergency bulk path for campaign steps when Frappe's Email Queue is too slow.
It renders each recipient exactly like `PersonalisedEmailQueue` and sends over
multiple authenticated SMTP connections in parallel.

**Nothing is sent automatically.** There is no hook, scheduler entry, or API
endpoint. A human must run the `send` command against a plan file and pass
`--confirm YES`.

## Why it exists

Normal campaign sends go through `Email Queue` one recipient at a time. In
practice that runs at roughly 10 recipients/minute, so a 4,000-recipient step
takes hours and can collide with the next scheduled step. A direct SMTP
connection can deliver ~1 message/second; with 24 connections, a 4,000-recipient
step is a few minutes (SMTP/provider throttling still applies).

## 1. Build a plan (never sends)

Run inside a pod that has the site and the app:

```bash
bench --site asset.glia.org console
```

```python
from campaign_personalise import parallel_sender as ps
ps.plan(
    "MAIL-CAMP-2026-00015",
    "GT2026 — E5 Giving Tuesday morning",
    "/home/frappe/frappe-bench/sites/asset.glia.org/private/files/parallel_plans/e5.jsonl",
)
```

Or via `python -m campaign_personalise.parallel_sender plan ...`.

This writes:

- `<plan>.jsonl` — one base64 MIME message per recipient
- `<plan>.meta.json` — campaign, Email Campaign, template, sender, count

The plan is only a file; no Communication, Email Queue row, or outbound
connection is created.

## 2. Inspect it (never sends)

```python
ps.preview(plan_path, n=5)
```

Check `to`, `subject`, `greeting`, `List-Unsubscribe` and
`List-Unsubscribe-Post`. Rendering uses the same Contact lookup, Jinja context,
unsubscribe marker replacement, `get_formatted_html(add_css=True)` and
`html_to_plain_text()` as the queue override.

## 3. Send (only with explicit approval)

```python
ps.send_plan(
    plan_path,
    confirm="YES",           # required; anything else is refused
    concurrency=24,          # SMTP connections
    record=True,             # stamp the step sent after a clean run
)
```

Behaviour:

- refuses unless `confirm == "YES"`
- re-checks global unsubscribe and group membership immediately before sending
- skips recipients already recorded as `sent` in `<plan>.results.jsonl`
  (re-running resumes instead of duplicating)
- retries a failed message once on a fresh connection
- writes a per-recipient result log with status/error
- prints progress every 100 messages
- with `record=True`, on a clean run creates a Communication under the Email
  Campaign and stamps the Campaign step's `Sent At`, so the normal 5-minute
  scheduler will not re-send the step

`--concurrency 24` is a reasonable starting point. The mail server allows up to
50 client connections; keep headroom for normal mail. Increasing concurrency
raises throughput until the provider or recipient domains throttle.

## Important limits

- **No Email Queue/Communication records.** Reporting stays in the local
  results log. If you need ERPNext-side reporting, create/record a
  Communication after the send or extend the tool.
- **Deliverability risk.** Pushing thousands of messages in minutes from one
  sender/IP can trigger recipient-provider throttling or reputation checks.
  SMTP acceptance is not inbox delivery.
- **Template changes invalidate plans.** Rebuild the plan after editing the
  Email Template, audience, or sender.
- **Unsubscribes after planning** are rechecked at send time, but the rendered
  body/header still contains the original signed URL — which is correct; a
  later click still lands on the one-click endpoint.

## Live test: E4 completion (30 Nov 2026)

The tool was used to finish E4 after the normal queue timed out:

- 5-recipient pilot: 5 sent, 0 failed
- Remaining run: **2,622 sent, 0 failed, 13 skipped** (all globally unsubscribed)
- Duration: **46 seconds** with 24 connections
- `record=True` reused the existing Communication `41ais5h5um` and stamped the
  E4 step `Sent At` at 20:33:32, so the normal scheduler cannot re-send it
- No new Email Queue rows were created for the parallel portion

Combined E4 delivery: 1,365 normal queue + 2,627 parallel = **3,992 of 4,005**;
13 unsubscribed contacts were correctly skipped. Results log:
`…/parallel_plans/e4_remaining.results.jsonl`.

The campaign-step scheduler (`9k8tqk7cuj`) was then **paused** so E5/E5b cannot
auto-fire through the slow queue before an explicit parallel send.

## Scheduled parallel sending (v0.3.5+)

Campaign Email Schedule rows have one relevant checkbox: **Send Via Parallel**.
That checkbox is both the routing choice and the approval — no second gate.

When **Send Via Parallel** is ticked:

1. `parallel_tasks.prepare_parallel_plans` runs every 5 minutes and, for steps due
   within the next 90 minutes, enqueues a plan render. The plan is written under
   `private/files/parallel_plans/` and the row shows **Prepared**.
2. `parallel_tasks.send_due_parallel_steps` runs every 5 minutes. It sends when the
   step is due and the plan is fresh (template modified and audience hash match).
3. The send job calls `send_plan(..., confirm="YES", record=True)`, records the
   Communication, stamps `Sent At`, stores sent/failed/skipped counts, and never
   falls back to the Email Queue.
4. The old `send_due_campaign_steps` skips rows with **Send Via Parallel**.

A stale plan, missing plan, or failed render is logged and **not sent**. If a send
fails or a stale plan is refused, **Send Via Parallel is switched off** so it does
not auto-retry every 5 minutes; a human must re-tick after fixing the cause.

## Reporting

Rows carry **Parallel Status**, **Parallel Sent**, **Parallel Failed**,
**Parallel Skipped**, **Parallel Result File**, **Parallel Error** and
**Parallel Completed At**. The Campaign form has a **Parallel Send Report** button
showing all parallel rows and their counts/errors. The per-recipient log remains
in the `.results.jsonl` file next to the plan.

## Plans generated 30 Nov 2026 (not sent)

Pre-rendered plans live on the site PVC:

- `/home/frappe/frappe-bench/sites/asset.glia.org/private/files/parallel_plans/e5.jsonl` — 4,003 recipients
- `/home/frappe/frappe-bench/sites/asset.glia.org/private/files/parallel_plans/e5b.jsonl` — 4,003 recipients
- `.meta.json` alongside each

Sample verification: `Dear Tarek,`, correct subject, `List-Unsubscribe` +
`List-Unsubscribe-Post: List-Unsubscribe=One-Click`, images absolute on
`asset.glia.org`, no `Sent via ERPNext` footer. Tarek is included.

Fake-SMTP dispatch benchmark: 500 messages in 3.6s with 24 workers. A real SMTP
connection delivers ~1 message/second, so 4,003 recipients should take roughly
**3–5 minutes** plus any provider throttling.

## Tests performed (no external sends)

- rendered plan sample: correct greeting (`Dear Tarek,`), subject, headers
- `Sent via ERPNext` footer absent
- images resolve to `https://asset.glia.org/...`
- four parallel SMTP authenticates succeeded (`NOOP` only, no messages)
- parallel dispatch with a fake SMTP object: 40/40 delivered, no network
- re-running a completed plan skipped all sent recipients
