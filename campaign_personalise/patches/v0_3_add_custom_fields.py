"""v0.3.0: Send At / Sent At fields on Campaign Email Schedule."""

import frappe


def execute():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_field

	fields = [
		{
			"fieldname": "send_at",
			"label": "Send At",
			"fieldtype": "Datetime",
			"insert_after": "send_after_days",
			"description": "Exact date and time (site time zone) for this step. When set, "
			"Send After Days is ignored and the app scheduler sends it once.",
		},
		{
			"fieldname": "sent_at",
			"label": "Sent At",
			"fieldtype": "Datetime",
			"insert_after": "send_at",
			"read_only": 1,
			"description": "When the step was sent (set by the app).",
		},
	]

	for df in fields:
		if not frappe.db.exists(
			"Custom Field", {"dt": "Campaign Email Schedule", "fieldname": df["fieldname"]}
		):
			create_custom_field("Campaign Email Schedule", df)
