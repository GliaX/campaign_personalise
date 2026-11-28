"""One-click (RFC 8058) unsubscribe endpoint.

Frappe's own ``frappe.email.queue.unsubscribe`` verifier rejects POST outright
(``valid_method = frappe.request.method == "GET"``), so a
``List-Unsubscribe-Post: List-Unsubscribe=One-Click`` header pointing at it
would silently do nothing. This endpoint keeps the same signature scheme but
accepts POST (and GET, for the in-body link) from mailbox providers.
"""

import hmac
from urllib.parse import parse_qsl

import frappe
from frappe import _
from frappe.utils import get_url
from frappe.utils.verified_command import _sign_message, get_signed_params

ONE_CLICK_METHOD = "/api/method/campaign_personalise.api.unsubscribe_one_click"


def one_click_url(email: str, doctype: str | None = None, name: str | None = None) -> str:
	params = {"email": email}
	if doctype:
		params["doctype"] = doctype
	if name:
		params["name"] = name
	return get_url(ONE_CLICK_METHOD + "?" + get_signed_params(params))


def _invalid():
	frappe.respond_as_web_page(
		_("Invalid Link"),
		_("This unsubscribe link is invalid or expired."),
		indicator_color="red",
	)


@frappe.whitelist(allow_guest=True)
def unsubscribe_one_click():
	query = frappe.safe_decode(getattr(frappe.local.request, "query_string", "") or "")
	marker = "&_signature="
	if marker not in query:
		return _invalid()

	params, given_signature = query.split(marker)
	if not hmac.compare_digest(given_signature, _sign_message(params)):
		return _invalid()

	values = dict(parse_qsl(params))
	email = (values.get("email") or "").strip().lower()
	if not email:
		return _invalid()

	doctype = values.get("doctype") or None
	name = values.get("name") or None

	try:
		frappe.get_doc(
			{
				"doctype": "Email Unsubscribe",
				"email": email,
				"reference_doctype": doctype,
				"reference_name": name,
			}
		).insert(ignore_permissions=True)
		frappe.db.commit()
	except frappe.DuplicateEntryError:
		frappe.db.rollback()

	frappe.respond_as_web_page(
		_("Unsubscribed"),
		_("{0} has been unsubscribed.").format(frappe.bold(email)),
		indicator_color="green",
	)


@frappe.whitelist()
def get_campaign_steps(email_campaign: str):
	"""List the campaign's steps and whether each one has been sent."""
	from campaign_personalise.tasks import is_step_sent

	doc = frappe.get_doc("Email Campaign", email_campaign)
	frappe.has_permission("Email Campaign", "write", doc=doc, throw=True)

	if not doc.campaign_name:
		return []

	campaign = frappe.get_doc("Campaign", doc.campaign_name)
	steps = []
	for row in campaign.campaign_schedules:
		steps.append(
			{
				"email_template": row.email_template,
				"send_at": str(row.get("send_at") or ""),
				"sent": is_step_sent(doc, row),
			}
		)
	return steps


@frappe.whitelist()
def send_campaign_step(email_campaign: str, email_template: str):
	"""Send one campaign step immediately (the Send now button)."""
	from campaign_personalise.tasks import is_step_sent, send_step

	doc = frappe.get_doc("Email Campaign", email_campaign)
	frappe.has_permission("Email Campaign", "write", doc=doc, throw=True)

	if not doc.campaign_name:
		frappe.throw(_("This Email Campaign has no Campaign linked to it."))

	campaign = frappe.get_doc("Campaign", doc.campaign_name)
	row = next(
		(row for row in campaign.campaign_schedules if row.email_template == email_template), None
	)
	if not row:
		frappe.throw(_("That step does not belong to this campaign."))
	if is_step_sent(doc, row):
		frappe.throw(_("This step has already been sent."))

	communication = send_step(doc, campaign, row, manual=True)
	return {"communication": communication}
