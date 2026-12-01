"""Scheduled sending for campaign steps with an explicit Send At time."""

import frappe
from frappe import _
from frappe.utils import get_datetime, now_datetime


def _step_filters(email_campaign, row):
	return {
		"reference_doctype": "Email Campaign",
		"reference_name": email_campaign.name,
		"email_template": row.email_template,
	}


def is_step_sent(email_campaign, row):
	"""A step is sent when it has a Sent At stamp or a Communication exists."""
	return bool(row.get("sent_at")) or bool(
		frappe.db.exists("Communication", _step_filters(email_campaign, row))
	)


def send_step(email_campaign, campaign, row, manual=False):
	"""Queue one campaign step and stamp it as sent.

	``manual`` is True for the Send now button: it also disables the daily
	scheduler for this row so the step cannot go out twice.
	"""
	if is_step_sent(email_campaign, row):
		return None

	from erpnext.crm.doctype.email_campaign.email_campaign import send_mail

	send_mail(row, email_campaign)

	communication = frappe.db.exists("Communication", _step_filters(email_campaign, row))
	if not communication:
		frappe.throw(
			_("Emails for {0} were not queued. Check the Error Log.").format(row.email_template)
		)

	row.db_set("sent_at", now_datetime())
	if manual:
		row.db_set("send_after_days", -1)

	frappe.db.commit()
	return communication


def send_due_campaign_steps():
	"""Cron (every 5 minutes): send steps whose Send At time has arrived."""
	now = now_datetime()

	for name in frappe.get_all(
		"Email Campaign", filters={"status": ("!=", "Unsubscribed")}, pluck="name"
	):
		email_campaign = frappe.get_doc("Email Campaign", name)
		if not email_campaign.campaign_name:
			continue

		campaign = frappe.get_doc("Campaign", email_campaign.campaign_name)

		for row in campaign.campaign_schedules:
			if row.get("parallel_send"):
				# This step is handled by the approval-gated parallel sender.
				continue
			if not row.get("send_at") or row.get("sent_at"):
				continue
			if get_datetime(row.send_at) > now:
				continue

			try:
				send_step(email_campaign, campaign, row)
			except Exception:
				frappe.db.rollback()
				frappe.log_error(
					title="Campaign step failed",
					message=f"Email Campaign {name}, template {row.email_template}\n\n"
					+ frappe.get_traceback(),
				)
