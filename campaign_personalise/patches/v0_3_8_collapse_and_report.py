"""v0.3.8: one-checkbox parallel sending + send result reporting."""

import frappe

REPORT_SCRIPT = r'''
frappe.ui.form.on("Campaign", {
	refresh(frm) {
		const rows = (frm.doc.campaign_schedules || []).filter((r) => r.parallel_send);
		if (!rows.length) return;

		frm.add_custom_button(__("Parallel Send Report"), () => {
			const esc = (v) => frappe.utils.escape_html(String(v ?? ""));
			let html = `
				<table class="table table-bordered table-sm">
				<thead><tr>
					<th>Template</th><th>Status</th><th>Send At</th><th>Sent At</th>
					<th>Sent</th><th>Failed</th><th>Skipped</th><th>Result file / error</th>
				</tr></thead><tbody>`;
			rows.forEach((r) => {
				const colour = r.parallel_status === "Sent" ? "green"
					: r.parallel_status === "Failed" ? "red"
					: r.parallel_status === "Prepared" ? "blue" : "gray";
				const detail = r.parallel_error
					? `<span class="text-danger">${esc(r.parallel_error).slice(0, 300)}</span>`
					: esc(r.parallel_result_file || r.parallel_plan || "");
				html += `<tr>
					<td>${esc(r.email_template)}</td>
					<td><span class="indicator-pill ${colour}">${esc(r.parallel_status || "—")}</span></td>
					<td>${esc(r.send_at || "")}</td>
					<td>${esc(r.sent_at || "")}</td>
					<td>${esc(r.parallel_sent_count ?? "")}</td>
					<td>${esc(r.parallel_failed_count ?? "")}</td>
					<td>${esc(r.parallel_skipped_count ?? "")}</td>
					<td class="small">${detail}</td>
				</tr>`;
			});
			html += `</tbody></table>
				<p class="text-muted small">Send Via Parallel is the approval: a ticked row
				prepares a plan at T−90 and sends it at Send At if the plan is fresh.</p>`;
			frappe.msgprint({ title: __("Parallel Send Report"), message: html, wide: true });
		});
	},
});
'''


def execute():
	# Collapse the two gates into one: Send Via Parallel is the approval.
	for fieldname in ("parallel_approved", "parallel_approved_at"):
		name = f"Campaign Email Schedule-{fieldname}"
		if frappe.db.exists("Custom Field", name):
			cf = frappe.get_doc("Custom Field", name)
			cf.hidden = 1
			cf.read_only = 1
			cf.in_list_view = 0
			cf.description = "Deprecated: Send Via Parallel is the approval in v0.3.8+."
			cf.save(ignore_permissions=True)

	name = "Campaign Email Schedule-parallel_send"
	if frappe.db.exists("Custom Field", name):
		cf = frappe.get_doc("Custom Field", name)
		cf.description = (
			"Tick to prepare and send this step with the parallel direct-SMTP sender. "
			"This is also the approval: it sends at Send At if the plan is fresh."
		)
		cf.save(ignore_permissions=True)

	fields = [
		{
			"fieldname": "parallel_sent_count",
			"label": "Parallel Sent",
			"fieldtype": "Int",
			"read_only": 1,
			"insert_after": "parallel_status",
			"in_list_view": 1,
		},
		{
			"fieldname": "parallel_failed_count",
			"label": "Parallel Failed",
			"fieldtype": "Int",
			"read_only": 1,
			"insert_after": "parallel_sent_count",
			"in_list_view": 1,
		},
		{
			"fieldname": "parallel_skipped_count",
			"label": "Parallel Skipped",
			"fieldtype": "Int",
			"read_only": 1,
			"insert_after": "parallel_failed_count",
		},
		{
			"fieldname": "parallel_completed_at",
			"label": "Parallel Completed At",
			"fieldtype": "Datetime",
			"read_only": 1,
			"insert_after": "parallel_skipped_count",
		},
		{
			"fieldname": "parallel_result_file",
			"label": "Parallel Result File",
			"fieldtype": "Data",
			"read_only": 1,
			"insert_after": "parallel_completed_at",
		},
		{
			"fieldname": "parallel_error",
			"label": "Parallel Error",
			"fieldtype": "Small Text",
			"read_only": 1,
			"insert_after": "parallel_result_file",
		},
	]
	from frappe.custom.doctype.custom_field.custom_field import create_custom_field

	for df in fields:
		if not frappe.db.exists(
			"Custom Field", {"dt": "Campaign Email Schedule", "fieldname": df["fieldname"]}
		):
			create_custom_field("Campaign Email Schedule", df)

	name = "Parallel Send Report"
	if frappe.db.exists("Client Script", name):
		doc = frappe.get_doc("Client Script", name)
		doc.script = REPORT_SCRIPT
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
				"script": REPORT_SCRIPT,
			}
		).insert(ignore_permissions=True)

	frappe.clear_cache()
