"""Per-recipient personalisation for ERPNext Email Campaign emails.

ERPNext's ``send_mail()`` renders an Email Template **once** with the Email Group as
``doc`` (see ``erpnext/crm/doctype/email_campaign/email_campaign.py``) and then sends
that single body to every member, so ``{{ doc.first_name }}`` falls back to
``Friend`` for everybody.

``Email Queue`` documents created by that path carry ``reference_doctype =
"Email Campaign"`` and a ``communication`` that points at the Communication which
stores the ``email_template`` used. Rather than monkey-patching ERPNext (hooks are
cached, so import-time patches are unreliable), this override re-renders each
queued message against its own Contact just before the queue row is inserted.
"""

import re

import frappe
from frappe.core.utils import html_to_plain_text
from frappe.email.doctype.email_queue.email_queue import EmailQueue
from frappe.email.email_body import get_formatted_html
from frappe.email.queue import get_unsubcribed_url
from frappe.utils import cstr

from campaign_personalise.overrides.mime import rewrite_message
from campaign_personalise.api import one_click_url
from campaign_personalise.utils import get_config

UNSUBSCRIBE_METHOD = "/api/method/frappe.email.queue.unsubscribe"
UNSUBSCRIBE_MARKER = re.compile(r"<!--\s*unsubscribe_url\s*-->")

CONFIG_MAP = {
	"organization_name": "OrganizationName",
	"organization_address": "OrganizationAddress",
	"disclaimer": "Disclaimer",
}


class PersonalisedEmailQueue(EmailQueue):
	def before_insert(self):
		if self.flags.get("campaign_personalised"):
			return

		if not self._is_campaign_send():
			return

		template = self._get_template()
		recipient = self._primary_recipient()
		if not template or not recipient:
			return

		self._personalise(template, recipient)
		self.flags.campaign_personalised = True

	# ------------------------------------------------------------------ helpers

	def _is_campaign_send(self) -> bool:
		# Core campaign sends do not set reference_doctype on the queue row; the
		# Communication they point at does, so resolve it from there.
		return bool(self.communication and self.recipients and self._campaign_reference())

	def _communication_details(self):
		if not self.communication:
			return None
		return frappe.db.get_value(
			"Communication",
			self.communication,
			["reference_doctype", "reference_name", "email_template"],
			as_dict=True,
		)

	def _campaign_reference(self):
		if self.reference_doctype == "Email Campaign" and self.reference_name:
			return self.reference_name
		communication = self._communication_details()
		if communication and communication.reference_doctype == "Email Campaign":
			return communication.reference_name
		return None

	def _get_template(self):
		"""Return the Email Template used by the campaign, via its Communication."""
		name = frappe.db.get_value("Communication", self.communication, "email_template")
		if not name or not frappe.db.exists("Email Template", name):
			return None
		return frappe.get_cached_doc("Email Template", name)

	def _primary_recipient(self) -> str | None:
		for row in self.recipients:
			if row.recipient:
				return cstr(row.recipient).strip()
		return None

	def _personalise(self, template, recipient: str) -> None:
		context = self._build_context(recipient)
		subject = frappe.render_template(template.subject or "", context, restrict_globals=True)
		body = frappe.render_template(template.response_ or "", context, restrict_globals=True)

		# Bake a signed, per-recipient unsubscribe URL in place of the placeholder.
		# Doing it here avoids Frappe's quoted-printable placeholder substitution,
		# which can soft-wrap the marker in the stored message.
		body = UNSUBSCRIBE_MARKER.sub(self._unsubscribe_url(recipient), body)

		html = get_formatted_html(
			subject,
			body,
			sender=self.sender,
			unsubscribe_link=None,
			add_css=True,
		)
		text = html_to_plain_text(html)
		headers = self._list_unsubscribe_headers(recipient)

		self.message = rewrite_message(self.message, subject, html, text, extra_headers=headers)
		# We inserted our own link; stop Frappe from appending another one.
		self.add_unsubscribe_link = 0

	def _build_context(self, email: str) -> dict:
		contact = self._find_contact(email)
		context = {}
		if contact:
			context.update(contact.as_dict())
		context["doc"] = contact or frappe._dict()
		context["recipient"] = email
		context["email"] = email
		context.update(self._configured_variables())
		context.setdefault("UnsubscribeLink", self._unsubscribe_url(email))
		return context

	def _find_contact(self, email: str):
		parent = frappe.db.get_value("Contact Email", {"email_id": email}, "parent")
		if not parent:
			parent = frappe.db.get_value("Contact", {"email_id": email}, "name")
		if not parent:
			parent = frappe.db.sql(
				"""select parent from `tabContact Email`
				   where lower(email_id) = lower(%s) limit 1""",
				email,
			)
			parent = parent[0][0] if parent else None
		return frappe.get_cached_doc("Contact", parent) if parent else None

	def _configured_variables(self) -> dict:
		config = get_config()
		return {
			target: config.get(source)
			for source, target in CONFIG_MAP.items()
			if config.get(source)
		}

	def _list_unsubscribe_headers(self, email: str) -> dict:
		"""RFC 2369 / RFC 8058 headers for mailbox-provider unsubscribe buttons.

		Frappe itself never emits these (and ``EmailBody.add_headers`` would
		prefix them with ``X-``), so the queue row carries them directly.
		"""
		url = one_click_url(email, "Email Campaign", self._campaign_reference())
		return {
			"List-Unsubscribe": f"<{url}>",
			"List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
		}

	def _unsubscribe_url(self, email: str) -> str:
		reference = self._campaign_reference()
		if not reference:
			return ""
		return get_unsubcribed_url(
			"Email Campaign",
			reference,
			email,
			UNSUBSCRIBE_METHOD,
			None,
		)
