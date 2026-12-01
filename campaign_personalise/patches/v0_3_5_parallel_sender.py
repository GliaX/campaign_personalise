"""v0.3.5: approval-gated parallel sending fields for Campaign steps."""

import frappe

FIELDS = [
	{
		"fieldname": "parallel_send",
		"label": "Send Via Parallel",
		"fieldtype": "Check",
		"default": "0",
		"insert_after": "sent_at",
		"in_list_view": 1,
		"description": "Prepare and send this step with the parallel direct-SMTP sender "
		"instead of the Email Queue. Requires Approve Parallel Send before it goes out.",
	},
	{
		"fieldname": "parallel_approved",
		"label": "Approve Parallel Send",
		"fieldtype": "Check",
		"default": "0",
		"insert_after": "parallel_send",
		"in_list_view": 1,
		"description": "Tick to authorise the prepared plan to send at Send At. "
		"The flag is cleared automatically after sending or if the plan is stale.",
	},
	{
		"fieldname": "parallel_approved_at",
		"label": "Parallel Approved At",
		"fieldtype": "Datetime",
		"read_only": 1,
		"insert_after": "parallel_approved",
	},
	{
		"fieldname": "parallel_status",
		"label": "Parallel Status",
		"fieldtype": "Data",
		"read_only": 1,
		"insert_after": "parallel_approved",
		"in_list_view": 1,
	},
	{
		"fieldname": "parallel_plan",
		"label": "Parallel Plan",
		"fieldtype": "Data",
		"read_only": 1,
		"insert_after": "parallel_status",
	},
	{
		"fieldname": "parallel_prepared_at",
		"label": "Parallel Prepared At",
		"fieldtype": "Datetime",
		"read_only": 1,
		"insert_after": "parallel_plan",
	},
	{
		"fieldname": "parallel_template_modified",
		"label": "Template Modified (plan)",
		"fieldtype": "Datetime",
		"read_only": 1,
		"insert_after": "parallel_prepared_at",
	},
	{
		"fieldname": "parallel_group_hash",
		"label": "Audience Hash (plan)",
		"fieldtype": "Data",
		"read_only": 1,
		"insert_after": "parallel_template_modified",
	},
]


def execute():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_field

	for df in FIELDS:
		if not frappe.db.exists(
			"Custom Field", {"dt": "Campaign Email Schedule", "fieldname": df["fieldname"]}
		):
			create_custom_field("Campaign Email Schedule", df)

	frappe.clear_cache()
