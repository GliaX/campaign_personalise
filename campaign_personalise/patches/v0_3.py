"""v0.3.0: per-step Send At times and a Send now button."""

import frappe

SEND_NOW_SCRIPT = r'''
frappe.ui.form.on("Email Campaign", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.status === "Unsubscribed") return;

		frm.add_custom_button(__("Send now"), () => {
			frappe.call({
				method: "campaign_personalise.api.get_campaign_steps",
				args: { email_campaign: frm.doc.name },
				callback: (r) => {
					const steps = (r.message || []).filter((s) => !s.sent);
					if (!steps.length) {
						frappe.msgprint(__("Every step for this campaign has already been sent."));
						return;
					}

					const labels = steps.map((s) =>
						s.email_template + (s.send_at ? "  (scheduled " + s.send_at + ")" : "")
					);

					const dialog = new frappe.ui.Dialog({
						title: __("Send a campaign step now"),
						fields: [
							{
								fieldname: "step",
								fieldtype: "Select",
								label: __("Step"),
								options: labels,
								reqd: 1,
							},
							{
								fieldname: "warning",
								fieldtype: "HTML",
								options:
									'<p class="text-muted small">' +
									__("Queues the step immediately for the full Email Group and marks it as sent. It will not be sent again by the scheduler.") +
									"</p>",
							},
						],
						primary_action_label: __("Send now"),
						primary_action(values) {
							const step = steps[labels.indexOf(values.step)];
							dialog.hide();
							frappe.call({
								method: "campaign_personalise.api.send_campaign_step",
								args: {
									email_campaign: frm.doc.name,
									email_template: step.email_template,
								},
								freeze: true,
								freeze_message: __("Queueing emails..."),
								callback: () => {
									frappe.show_alert({
										message: __("Step queued for sending"),
										indicator: "green",
									});
									frm.reload_doc();
								},
							});
						},
					});
					dialog.show();
				},
			});
		}, __("Actions"));
	},
});
'''


def add_custom_fields():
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
		if not frappe.db.exists("Custom Field", {"dt": "Campaign Email Schedule", "fieldname": df["fieldname"]}):
			create_custom_field("Campaign Email Schedule", df)


def add_send_now_button():
	name = "Email Campaign Send Now"
	if frappe.db.exists("Client Script", name):
		doc = frappe.get_doc("Client Script", name)
		doc.script = SEND_NOW_SCRIPT
		doc.enabled = 1
		doc.save(ignore_permissions=True)
	else:
		frappe.get_doc(
			{
				"doctype": "Client Script",
				"name": name,
				"dt": "Email Campaign",
				"view": "Form",
				"enabled": 1,
				"script": SEND_NOW_SCRIPT,
			}
		).insert(ignore_permissions=True)
