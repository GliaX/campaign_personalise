import email.message

import frappe
from frappe.email.doctype.email_queue.email_queue import EmailQueue
from frappe.tests.utils import FrappeTestCase

from campaign_personalise.overrides.email_queue import PersonalisedEmailQueue


def sample_message():
	msg = email.message.EmailMessage()
	msg["Subject"] = "Hello Friend"
	msg["From"] = "test@example.com"
	msg["To"] = "alice@example.com"
	msg.set_content("Dear Friend, unsubscribe here")
	msg.add_alternative(
		'<p>Dear Friend,</p><p><a href="<!--unsubscribe_url-->">Unsubscribe</a></p>',
		subtype="html",
	)
	return msg.as_string()


class TestCampaignPersonalisation(FrappeTestCase):
	def setUp(self):
		self.contact = frappe.get_doc(
			{
				"doctype": "Contact",
				"first_name": "Alice",
				"email_ids": [{"email_id": "alice@example.com", "is_primary": 1}],
			}
		).insert(ignore_permissions=True)

		self.template = frappe.get_doc(
			{
				"doctype": "Email Template",
				"subject": "Hello {{ doc.first_name }}",
				"response": (
					"<p>Dear {{ doc.first_name|default('Friend', true) }},</p>"
					'<p><a href="<!--unsubscribe_url-->">Unsubscribe</a></p>'
				),
			}
		).insert(ignore_permissions=True)

		self.communication = frappe.get_doc(
			{
				"doctype": "Communication",
				"communication_type": "Communication",
				"communication_medium": "Email",
				"subject": "Hello Friend",
				"content": "<p>Dear Friend,</p>",
				"sender": "test@example.com",
				"recipients": "alice@example.com",
				"sent_or_received": "Sent",
				"email_template": self.template.name,
			}
		).insert(ignore_permissions=True)

	def _make_queue(self):
		return PersonalisedEmailQueue.new(
			{
				"recipients": ["alice@example.com"],
				"message": sample_message(),
				"reference_doctype": "Email Campaign",
				"reference_name": "Test Campaign",
				"communication": self.communication.name,
				"sender": "test@example.com",
				"add_unsubscribe_link": 1,
			}
		)

	def test_campaign_message_personalised(self):
		queue = self._make_queue()
		self.assertIn("Alice", queue.message)
		self.assertNotIn("Dear Friend,", queue.message)
		self.assertEqual(queue.add_unsubscribe_link, 0)

	def test_subject_personalised(self):
		queue = self._make_queue()
		self.assertIn("Subject: Hello Alice", queue.message)

	def test_unsubscribe_link_baked_in(self):
		queue = self._make_queue()
		self.assertIn("/api/method/frappe.email.queue.unsubscribe", queue.message)
		self.assertNotIn("<!--unsubscribe_url-->", queue.message)

	def test_list_unsubscribe_headers(self):
		import email
		queue = self._make_queue()
		msg = email.message_from_string(queue.message)
		self.assertIn("<http", msg["List-Unsubscribe"])
		self.assertIn("unsubscribe", msg["List-Unsubscribe"])
		self.assertEqual(msg["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")

	def test_non_campaign_queue_untouched(self):
		queue = EmailQueue.new(
			{
				"recipients": ["alice@example.com"],
				"message": sample_message(),
				"reference_doctype": "ToDo",
				"reference_name": "Some ToDo",
				"sender": "test@example.com",
			}
		)
		self.assertIn("Dear Friend,", queue.message)
