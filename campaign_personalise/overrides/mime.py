"""Pure MIME helpers (no Frappe imports) so they can be unit-tested standalone."""

from email import policy
from email.parser import Parser


def rewrite_message(message: str, subject: str, html: str, text: str) -> str:
	"""Return ``message`` with a new Subject header and new text/html parts.

	``message`` is the full MIME string stored on the Email Queue row.
	"""
	msg = Parser(policy=policy.default).parsestr(message or "")

	if msg.get("Subject") is not None:
		msg.replace_header("Subject", subject)
	else:
		msg["Subject"] = subject

	for part in msg.walk():
		if part.get_content_maintype() == "multipart":
			continue
		if part.get_content_type() == "text/html":
			part.set_content(html, subtype="html", charset="utf-8")
		elif part.get_content_type() == "text/plain":
			part.set_content(text, subtype="plain", charset="utf-8")

	return msg.as_string()
