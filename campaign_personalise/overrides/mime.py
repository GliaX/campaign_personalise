"""Pure MIME helpers (no Frappe imports) so they can be unit-tested standalone."""

from email import policy
from email.parser import Parser


def rewrite_message(
	message: str,
	subject: str,
	html: str,
	text: str,
	extra_headers: dict | None = None,
) -> str:
	"""Return ``message`` with a new Subject, new text/html parts, and headers.

	``message`` is the full MIME string stored on the Email Queue row.
	``extra_headers`` are set verbatim on the top-level message (e.g.
	List-Unsubscribe / List-Unsubscribe-Post).
	"""
	msg = Parser(policy=policy.default).parsestr(message or "")

	if msg.get("Subject") is not None:
		msg.replace_header("Subject", subject)
	else:
		msg["Subject"] = subject

	for key, value in (extra_headers or {}).items():
		if value is None:
			continue
		if msg.get(key) is not None:
			msg.replace_header(key, value)
		else:
			msg[key] = value

	for part in msg.walk():
		if part.get_content_maintype() == "multipart":
			continue
		if part.get_content_type() == "text/html":
			part.set_content(html, subtype="html", charset="utf-8")
		elif part.get_content_type() == "text/plain":
			part.set_content(text, subtype="plain", charset="utf-8")

	return msg.as_string()
