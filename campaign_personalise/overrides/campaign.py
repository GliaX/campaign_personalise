"""Campaign validation: let the app own explicitly timed steps."""

import frappe
from frappe import _


def validate_campaign(doc, method=None):
	"""Steps with a Send At time must not also fire from the daily scheduler.

	ERPNext sends a step when ``start_date + send_after_days == today``. We set
	the offset to -1 so that can never happen for an explicitly timed step; the
	app's 5-minute scheduler sends it instead.
	"""
	if not doc.get("campaign_schedules"):
		return

	for row in doc.campaign_schedules:
		if row.get("send_at"):
			row.send_after_days = -1
		elif row.send_after_days in (None, ""):
			frappe.throw(
				_("Campaign Email Schedule row {0}: set Send At or Send After Days.").format(row.idx)
			)
