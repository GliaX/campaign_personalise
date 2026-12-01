"""T−90 preparation and parallel sending for Campaign steps.

Rows marked ``parallel_send`` are prepared ahead of time and sent at their
Send At if the plan is fresh. ``parallel_send`` is both the routing choice and
the approval; there is no second checkbox.

Two cron tasks are registered in hooks.py:

* ``prepare_parallel_plans`` — for steps due within the next 90 minutes, render a
  plan file if there is no fresh one.
* ``send_due_parallel_steps`` — for due steps, enqueue the parallel send job.
  Never falls back to the Email Queue.

The actual rendering/dispatch lives in ``parallel_sender.py``.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import timedelta
from collections import Counter
from pathlib import Path

import frappe
from frappe import _
from frappe.utils import get_datetime, now_datetime

from campaign_personalise import parallel_sender as ps

PREPARE_WINDOW_MINUTES = 90
STALE_PREPARING_MINUTES = 30
QUEUE = "long"
PREPARE_TIMEOUT = 2400  # 40 min; rendering ~13 min
SEND_TIMEOUT = 3600  # 60 min; normal send ~1-2 min
CONCURRENCY = 24


# --------------------------------------------------------------------- helpers


def _email_campaign_for(name: str) -> str | None:
	rows = frappe.get_all(
		"Email Campaign",
		filters={
			"campaign_name": name,
			"email_campaign_for": "Email Group",
			"status": ("!=", "Unsubscribed"),
		},
		pluck="name",
		order_by="creation desc",
		limit=1,
	)
	return rows[0] if rows else None


def _plan_path(campaign: str, template: str) -> str:
	slug = re.sub(r"[^a-z0-9]+", "-", f"{campaign}-{template}".lower()).strip("-")[:80]
	digest = hashlib.sha1(f"{campaign}\0{template}".encode()).hexdigest()[:10]
	path = Path(frappe.get_site_path("private", "files", "parallel_plans"))
	path.mkdir(parents=True, exist_ok=True)
	return str(path / f"{slug}-{digest}.jsonl")


def _result_path(plan: str) -> str:
	return str(Path(plan).with_suffix(".results.jsonl"))


def _plan_status(row) -> str:
	return (row.get("parallel_status") or "").strip()


def _set(row, field: str, value):
	"""Set a field on a child document or a get_all dict row."""
	setter = getattr(row, "db_set", None)
	if callable(setter):
		setter(field, value)
	else:
		frappe.db.set_value("Campaign Email Schedule", row["name"], field, value)


def _is_due_window(send_at, now, minutes=PREPARE_WINDOW_MINUTES) -> bool:
	if not send_at:
		return False
	when = get_datetime(send_at)
	return now <= when <= now + timedelta(minutes=minutes)


def _plan_fresh(row) -> bool:
	"""Validate the plan against the current template and active audience."""
	plan = row.get("parallel_plan")
	if not plan or not Path(plan).exists():
		return False
	try:
		meta = json.loads(Path(plan + ".meta.json").read_text(encoding="utf-8"))
	except Exception:
		return False

	email_campaign = _email_campaign_for(row.parent)
	if not email_campaign:
		return False
	if meta.get("campaign") != row.parent:
		return False
	if meta.get("email_campaign") != email_campaign:
		return False
	if meta.get("email_template") != row.email_template:
		return False

	current_modified = frappe.db.get_value("Email Template", row.email_template, "modified")
	planned_modified = meta.get("template_modified")
	if not current_modified or not planned_modified:
		return False
	if get_datetime(current_modified) > get_datetime(planned_modified):
		return False

	group = frappe.db.get_value("Email Campaign", email_campaign, "recipient")
	if not group or not meta.get("group_hash"):
		return False
	return meta["group_hash"] == ps.group_hash(group)


def _mark_preparing(row, email_campaign):
	plan = _plan_path(row.parent, row.email_template)
	_set(row, "parallel_status", "Preparing")
	_set(row, "parallel_plan", plan)
	return plan


def _mark_failed(row, title, message, disable_parallel=False):
	_set(row, "parallel_status", "Failed")
	_set(row, "parallel_error", message[:1000])
	if disable_parallel:
		# With one checkbox there is no approval to clear; disable the route so
		# a failed send is not retried every 5 minutes. A human must re-tick it.
		_set(row, "parallel_send", 0)
	frappe.db.commit()
	frappe.log_error(title=title, message=message)


def _release_lock(key: str):
	try:
		frappe.cache.delete_value(key)
	except Exception:
		pass


# ------------------------------------------------------------------ scheduler


def prepare_parallel_plans():
	"""Cron: render plans for parallel steps due within the next 90 minutes."""
	now = now_datetime()
	rows = frappe.get_all(
		"Campaign Email Schedule",
		filters={"parallel_send": 1},
		fields=[
			"name",
			"parent",
			"idx",
			"email_template",
			"send_at",
			"sent_at",
			"parallel_status",
			"parallel_plan",
			"modified",
		],
	)

	for row in rows:
		if row.sent_at or not _is_due_window(row.send_at, now):
			continue
		status = _plan_status(row)
		if status in ("Prepared", "Sending", "Sent"):
			if status == "Prepared" and _plan_fresh(row):
				continue
			if status in ("Sending", "Sent"):
				continue
		if status == "Preparing":
			# A worker may have died; allow a retry after the stale window.
			if row.modified and get_datetime(row.modified) > now - timedelta(minutes=STALE_PREPARING_MINUTES):
				continue

		email_campaign = _email_campaign_for(row.parent)
		if not email_campaign:
			continue
		plan = _mark_preparing(row, email_campaign)
		frappe.db.commit()
		frappe.enqueue(
			"campaign_personalise.parallel_tasks.render_parallel_plan",
			queue=QUEUE,
			timeout=PREPARE_TIMEOUT,
			job_name=f"parallel-prepare-{row.name}"[:120],
			campaign=row.parent,
			email_template=row.email_template,
			email_campaign=email_campaign,
			plan=plan,
		)


def render_parallel_plan(campaign: str, email_template: str, email_campaign: str, plan: str):
	"""Render one plan (worker job). Does not send."""
	row = _get_row(campaign, email_template)
	if not row or row.sent_at:
		return
	try:
		ps.plan(email_campaign, email_template, plan)
		meta_path = plan + ".meta.json"
		meta = json.loads(Path(meta_path).read_text(encoding="utf-8"))
		row.db_set("parallel_status", "Prepared")
		row.db_set("parallel_prepared_at", now_datetime())
		row.db_set("parallel_template_modified", meta.get("template_modified") or None)
		row.db_set("parallel_group_hash", meta.get("group_hash") or None)
		frappe.db.commit()
	except Exception:
		_mark_failed(
			row,
			"Parallel plan render failed",
			f"Campaign {campaign}, template {email_template}\n\n" + frappe.get_traceback(),
		)
		raise


def send_due_parallel_steps():
	"""Cron: enqueue approved, due parallel steps. Never uses Email Queue."""
	now = now_datetime()
	rows = frappe.get_all(
		"Campaign Email Schedule",
		filters={"parallel_send": 1},
		fields=[
			"name",
			"parent",
			"email_template",
			"send_at",
			"sent_at",
			"parallel_status",
			"parallel_plan",
			"modified",
		],
	)

	for row in rows:
		if row.sent_at:
			continue
		if not row.send_at or get_datetime(row.send_at) > now:
			continue
		if _plan_status(row) not in ("Prepared", "Failed"):
			continue
		if not _plan_fresh(row):
			# Do not silently send a stale plan and do not fall back to the queue.
			_mark_failed(
				row,
				"Parallel send refused: plan not fresh",
				f"Campaign {row.parent}, template {row.email_template}, plan {row.parallel_plan}",
				disable_parallel=True,
			)
			continue

		key = f"parallel-send:{row.parent}:{row.email_template}"
		if frappe.cache.get_value(key):
			continue
		frappe.cache.set_value(key, "1", expires_in_sec=SEND_TIMEOUT)

		email_campaign = _email_campaign_for(row.parent)
		_set(row, "parallel_status", "Sending")
		frappe.db.commit()
		frappe.enqueue(
			"campaign_personalise.parallel_tasks.send_parallel_step",
			queue=QUEUE,
			timeout=SEND_TIMEOUT,
			job_name=f"parallel-send-{row.name}"[:120],
			campaign=row.parent,
			email_template=row.email_template,
			email_campaign=email_campaign,
			plan=row.parallel_plan,
			lock_key=key,
		)


def send_parallel_step(
	campaign: str,
	email_template: str,
	email_campaign: str,
	plan: str,
	lock_key: str,
):
	"""Parallel send worker job (Send Via Parallel is the approval)."""
	row = _get_row(campaign, email_template)
	if not row or row.sent_at:
		_release_lock(lock_key)
		return
	if not _plan_fresh(row):
		_release_lock(lock_key)
		_mark_failed(
			row,
			"Parallel send refused: plan not fresh",
			f"Campaign {campaign}, template {email_template}, plan {plan}",
			disable_parallel=True,
		)
		return

	try:
		result = ps.send_plan(
			plan,
			confirm="YES",
			concurrency=CONCURRENCY,
			record=True,
		)
		counts = _result_counts(result.get("results"))
		_set(row, "parallel_sent_count", counts.get("sent", 0))
		_set(row, "parallel_failed_count", counts.get("failed", 0))
		_set(row, "parallel_skipped_count", result.get("skipped", 0))
		_set(row, "parallel_completed_at", now_datetime())
		_set(row, "parallel_result_file", result.get("results") or "")
		if result.get("failed"):
			raise frappe.ValidationError(
				f"{result['failed']} recipients failed; see {result.get('results')}"
			)
		_set(row, "parallel_status", "Sent")
		_set(row, "parallel_error", "")
		_set(row, "sent_at", now_datetime())
		frappe.db.commit()
	except Exception:
		_mark_failed(
			row,
			"Parallel send failed",
			f"Campaign {campaign}, template {email_template}, plan {plan}\n\n"
			+ frappe.get_traceback(),
			disable_parallel=True,
		)
	finally:
		_release_lock(lock_key)


def _result_counts(result_path: str | None) -> dict:
	if not result_path or not Path(result_path).exists():
		return {}
	counts = Counter()
	with open(result_path, encoding="utf-8") as fh:
		for line in fh:
			try:
				counts[json.loads(line).get("status") or "unknown"] += 1
			except Exception:
				continue
	return dict(counts)


def _get_row(campaign: str, email_template: str):
	parent = frappe.get_doc("Campaign", campaign)
	for row in parent.campaign_schedules:
		if row.email_template == email_template:
			return row
	return None
