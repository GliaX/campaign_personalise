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
