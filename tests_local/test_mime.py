import re
import unittest
from email import message_from_string, policy

from campaign_personalise.overrides.mime import rewrite_message

SAMPLE = "\n".join(
	[
		"Subject: Hello Friend",
		"From: test@example.com",
		"To: alice@example.com",
		"MIME-Version: 1.0",
		'Content-Type: multipart/alternative; boundary="BOUND"',
		"",
		"--BOUND",
		"Content-Type: text/plain; charset=utf-8",
		"",
		"Dear Friend,",
		"--BOUND",
		"Content-Type: text/html; charset=utf-8",
		"",
		"<p>Dear Friend,</p>",
		"--BOUND--",
		"",
	]
)


class TestRewriteMessage(unittest.TestCase):
	def test_replaces_subject_and_parts(self):
		out = rewrite_message(SAMPLE, "Hello Alice", "<p>Dear Alice,</p>", "Dear Alice,")
		self.assertIn("Subject: Hello Alice", out)
		self.assertIn("Dear Alice,", out)
		self.assertNotIn("Dear Friend,", out)

		msg = message_from_string(out, policy=policy.default)
		html = next(p for p in msg.walk() if p.get_content_type() == "text/html")
		self.assertIn("Dear Alice,", html.get_content())

	def test_extra_headers_are_set(self):
		out = rewrite_message(
			SAMPLE, "Hello Alice", "<p>Dear Alice,</p>", "Dear Alice,",
			extra_headers={
				"List-Unsubscribe": "<https://example.com/api/method/unsubscribe?email=a%40b.c&_signature=x>",
				"List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
			},
		)
		msg = message_from_string(out, policy=policy.default)
		self.assertIn("<https://example.com/api/method/unsubscribe", msg["List-Unsubscribe"])
		self.assertEqual(msg["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")

	def test_quoted_printable_body_is_decoded_and_replaced(self):
		import quopri

		encoded = quopri.encodestring(
			'<p>Dear Friend,</p><p><a href="<!--unsubscribe_url-->">Unsubscribe</a></p>'.encode()
		).decode()
		sample = SAMPLE.replace("<p>Dear Friend,</p>", encoded).replace(
			"Content-Type: text/html; charset=utf-8",
			"Content-Type: text/html; charset=utf-8\nContent-Transfer-Encoding: quoted-printable",
		)
		out = rewrite_message(sample, "Hello Alice", '<p>Dear Alice,</p><a href="https://x">U</a>', "x")
		msg = message_from_string(out, policy=policy.default)
		html = next(p for p in msg.walk() if p.get_content_type() == "text/html")
		self.assertIn("Dear Alice,", html.get_content())
		self.assertNotIn("unsubscribe_url", html.get_content())


if __name__ == "__main__":
	unittest.main()
