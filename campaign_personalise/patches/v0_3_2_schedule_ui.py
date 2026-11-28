"""v0.3.2: make Send At usable in the Campaign schedule grid."""

import frappe

SEND_AT_HELPER = r'''
frappe.ui.form.on("Campaign Email Schedule", {
	send_at(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (row.send_at) {
			frappe.model.set_value(cdt, cdn, "send_after_days", -1);
		} else if (row.send_after_days === -1) {
			frappe.model.set_value(cdt, cdn, "send_after_days", 0);
		}
	},
});

frappe.ui.form.on("Campaign", {
	refresh(frm) {
		(frm.doc.campaign_schedules || []).forEach((row) => {
			if (row.send_at && row.send_after_days !== -1) {
				frappe.model.set_value(row.doctype, row.name, "send_after_days", -1);
			}
		});
	},
	validate(frm) {
		(frm.doc.campaign_schedules || []).forEach((row) => {
			const none = row.send_after_days === null || row.send_after_days === undefined || row.send_after_days === "";
			if (!row.send_at && none) {
				frappe.throw(__("Row {0}: set Send At or Send After Days.", [row.idx]));
			}
		});
	},
});
'''


def execute():
	for fieldname in ("send_at", "sent_at"):
		name = f"Campaign Email Schedule-{fieldname}"
		if frappe.db.exists("Custom Field", name):
			cf = frappe.get_doc("Custom Field", name)
			if not cf.in_list_view:
				cf.in_list_view = 1
				cf.save(ignore_permissions=True)

	if not frappe.db.exists(
		"Property Setter",
		{"doc_type": "Campaign Email Schedule", "field_name": "send_after_days", "property": "reqd"},
	):
		frappe.get_doc(
			{
				"doctype": "Property Setter",
				"doctype_or_field": "DocField",
				"doc_type": "Campaign Email Schedule",
				"field_name": "send_after_days",
				"property": "reqd",
				"value": "0",
				"property_type": "Check",
			}
		).insert(ignore_permissions=True)

	name = "Campaign Send At Helper"
	if frappe.db.exists("Client Script", name):
		doc = frappe.get_doc("Client Script", name)
		doc.script = SEND_AT_HELPER
		doc.enabled = 1
		doc.save(ignore_permissions=True)
	else:
		frappe.get_doc(
			{
				"doctype": "Client Script",
				"name": name,
				"dt": "Campaign",
				"view": "Form",
				"enabled": 1,
				"script": SEND_AT_HELPER,
			}
		).insert(ignore_permissions=True)
