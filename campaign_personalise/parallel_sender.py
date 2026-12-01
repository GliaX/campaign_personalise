"""Parallel direct-SMTP sender for mass campaign steps.

This is an **emergency bulk path** that bypasses Frappe's Email Queue when the
normal queue is too slow. It renders every recipient exactly like
``PersonalisedEmailQueue`` (per-recipient Jinja, baked unsubscribe link, and
RFC 2369/8058 headers), writes the finished messages to a plan file, and can
then send them over several SMTP connections in parallel.

Safety rules:

* ``plan`` never sends anything. It only reads the database and writes files.
* ``send_plan`` refuses to run unless ``confirm`` is exactly ``"YES"``.
* It is not wired to hooks or the scheduler. Nothing sends unless a human
  explicitly invokes the send command with a plan file.
* Unsubscribes are rechecked immediately before sending, not only at plan time.

Typical use (dry-run first)::

    python -m campaign_personalise.parallel_sender plan \\
        --email-campaign MAIL-CAMP-2026-00015 \\
        --template "GT2026 — E5 Giving Tuesday morning" \\
        --out /tmp/e5.jsonl

    python -m campaign_personalise.parallel_sender preview --plan /tmp/e5.jsonl

    # ONLY when a human has approved:
    python -m campaign_personalise.parallel_sender send \\
        --plan /tmp/e5.jsonl --confirm YES --concurrency 24
"""

from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import json
import os
import queue
import re
import smtplib
import ssl
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from pathlib import Path

import frappe
from frappe.core.utils import html_to_plain_text
from frappe.email.email_body import get_formatted_html
from frappe.email.queue import get_unsubcribed_url
from frappe.utils import cstr, now_datetime

from campaign_personalise.api import one_click_url
from campaign_personalise.overrides.email_queue import (
	CONFIG_MAP,
	UNSUBSCRIBE_MARKER,
	UNSUBSCRIBE_METHOD,
)
from campaign_personalise.utils import get_config

PLAN_VERSION = 1
DEFAULT_CONCURRENCY = 24
DEFAULT_SENDER = "Glia <info@glia.org>"
# Reconnect after this many messages on one connection. Short enough to avoid
# stale sockets; long enough to keep the TLS handshake overhead negligible.
RECONNECT_AFTER = 250


# --------------------------------------------------------------------- rendering


def _find_contact(email: str):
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


def _unsubscribe_url(email: str, email_campaign: str) -> str:
	return get_unsubcribed_url(
		"Email Campaign",
		email_campaign,
		email,
		UNSUBSCRIBE_METHOD,
		None,
	)


def _list_unsubscribe_headers(email: str, email_campaign: str) -> dict:
	url = one_click_url(email, "Email Campaign", email_campaign)
	return {
		"List-Unsubscribe": f"<{url}>",
		"List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
	}


def _configured_variables() -> dict:
	config = get_config()
	return {
		target: config.get(source)
		for source, target in CONFIG_MAP.items()
		if config.get(source)
	}


def _context(email: str, email_campaign: str) -> dict:
	contact = _find_contact(email)
	context = {}
	if contact:
		context.update(contact.as_dict())
	context["doc"] = contact or frappe._dict()
	context["recipient"] = email
	context["email"] = email
	context.update(_configured_variables())
	context.setdefault("UnsubscribeLink", _unsubscribe_url(email, email_campaign))
	return context


def render_message(email: str, template, sender: str, email_campaign: str) -> EmailMessage:
	"""Render one recipient's message the same way the queue override does."""
	context = _context(email, email_campaign)
	subject = frappe.render_template(template.subject or "", context, restrict_globals=True)
	body = frappe.render_template(template.response_ or "", context, restrict_globals=True)
	body = UNSUBSCRIBE_MARKER.sub(_unsubscribe_url(email, email_campaign), body)

	html = get_formatted_html(
		subject,
		body,
		sender=sender,
		unsubscribe_link=None,
		add_css=True,
	)
	text = html_to_plain_text(html)
	headers = _list_unsubscribe_headers(email, email_campaign)

	msg = EmailMessage()
	msg["From"] = sender
	msg["To"] = email
	msg["Subject"] = subject
	msg["Message-ID"] = make_msgid(domain="asset.glia.org")
	msg["Date"] = formatdate(localtime=True)
	for key, value in headers.items():
		msg[key] = value
	msg.set_content(text)
	msg.add_alternative(html, subtype="html")
	return msg


# --------------------------------------------------------------------------- plan


@dataclass
class PlanMeta:
	campaign: str
	email_campaign: str
	email_template: str
	sender: str
	created: str
	recipients: int
	template_modified: str
	group_hash: str


def _group_name(email_campaign: str) -> str:
	doc = frappe.get_doc("Email Campaign", email_campaign)
	if doc.email_campaign_for != "Email Group":
		frappe.throw("Only Email Group based Email Campaigns are supported by this tool.")
	return doc.recipient


def _active_group_members(group: str) -> list[str]:
	rows = frappe.get_all(
		"Email Group Member",
		filters={"email_group": group, "unsubscribed": 0},
		pluck="email",
	)
	seen = set()
	out = []
	for row in rows:
		email = cstr(row).strip()
		if email and email.lower() not in seen:
			seen.add(email.lower())
			out.append(email)
	return out


def group_hash(group: str) -> str:
	emails = sorted({cstr(e).strip().lower() for e in _active_group_members(group) if cstr(e).strip()})
	return hashlib.sha256("\n".join(emails).encode("utf-8")).hexdigest()


def _globally_unsubscribed(email: str) -> bool:
	return bool(
		frappe.db.exists("Email Unsubscribe", {"email": email, "global_unsubscribe": 1})
	)


def plan(
	email_campaign: str,
	email_template: str,
	out_path: str,
	limit: int | None = None,
	sender: str = DEFAULT_SENDER,
	exclude_emails: list[str] | None = None,
) -> dict:
	"""Render every message to a JSONL plan file. Does not send anything."""
	email_campaign_doc = frappe.get_doc("Email Campaign", email_campaign)
	campaign_name = email_campaign_doc.campaign_name
	if not campaign_name:
		frappe.throw("Email Campaign has no Campaign linked.")
	campaign = frappe.get_doc("Campaign", campaign_name)
	row = next(
		(r for r in campaign.campaign_schedules if r.email_template == email_template),
		None,
	)
	if not row:
		frappe.throw(f"{email_template} is not a step of Campaign {campaign_name}.")
	template = frappe.get_cached_doc("Email Template", email_template)

	recipients = _active_group_members(_group_name(email_campaign))
	excluded = {cstr(e).strip().lower() for e in (exclude_emails or []) if cstr(e).strip()}
	if excluded:
		recipients = [r for r in recipients if r.strip().lower() not in excluded]
	if limit:
		recipients = recipients[: int(limit)]

	path = Path(out_path)
	path.parent.mkdir(parents=True, exist_ok=True)
	tmp = path.with_suffix(path.suffix + ".tmp")

	rendered = 0
	started = time.time()
	with tmp.open("w", encoding="utf-8") as fh:
		for i, email in enumerate(recipients, 1):
			msg = render_message(email, template, sender, email_campaign)
			record = {
				"version": PLAN_VERSION,
				"to": email,
				"message_id": msg["Message-ID"],
				"message_b64": base64.b64encode(msg.as_bytes()).decode("ascii"),
			}
			fh.write(json.dumps(record, ensure_ascii=False) + "\n")
			rendered += 1
			if i % 100 == 0:
				print(f"rendered {i}/{len(recipients)} in {time.time() - started:.1f}s", flush=True)
	tmp.replace(path)

	meta = PlanMeta(
		campaign=campaign_name,
		email_campaign=email_campaign,
		email_template=email_template,
		sender=sender,
		created=str(now_datetime()),
		recipients=rendered,
		template_modified=str(template.modified or ""),
		group_hash=group_hash(_group_name(email_campaign)),
	)
	meta_path = path.with_suffix(path.suffix + ".meta.json")
	meta_path.write_text(json.dumps(meta.__dict__, indent=2), encoding="utf-8")
	return {
		"plan": str(path),
		"meta": str(meta_path),
		"recipients": rendered,
		"seconds": round(time.time() - started, 1),
	}


def preview(plan_path: str, n: int = 3) -> list[dict]:
	"""Print a few rendered messages without sending anything."""
	rows = []
	with open(plan_path, encoding="utf-8") as fh:
		for line in fh:
			if len(rows) >= n:
				break
			record = json.loads(line)
			msg = message_from_bytes(base64.b64decode(record["message_b64"]), policy=policy.default)
			html_part = msg.get_body(preferencelist=("html",))
			html = html_part.get_content() if html_part else ""
			match = re.search(r"Dear[^<]{0,60},", html)
			rows.append(
				{
					"to": record["to"],
					"subject": msg["Subject"],
					"greeting": match.group(0) if match else None,
					"list_unsubscribe": bool(msg.get("List-Unsubscribe")),
					"list_unsubscribe_post": msg.get("List-Unsubscribe-Post"),
				}
			)
	return rows


# --------------------------------------------------------------------------- send


def record_step_sent(plan_path: str, result_path: str | None = None) -> str:
	"""Create a Communication and stamp the Campaign step so the normal
	scheduler does not send it again after a parallel send."""
	meta, rows = _load_plan(plan_path)
	comm = frappe.db.exists(
		"Communication",
		{
			"reference_doctype": "Email Campaign",
			"reference_name": meta["email_campaign"],
			"email_template": meta["email_template"],
		},
	)
	if comm:
		# A partial normal-queue send already created this Communication. Do not
		# create a duplicate; just make sure the step is stamped sent.
		campaign = frappe.get_doc("Campaign", meta["campaign"])
		for row in campaign.campaign_schedules:
			if row.email_template == meta["email_template"]:
				row.db_set("sent_at", now_datetime())
				break
		frappe.db.commit()
		return comm

	result_path = result_path or str(Path(plan_path).with_suffix(".results.jsonl"))
	sent_recipients = []
	if Path(result_path).exists():
		with open(result_path, encoding="utf-8") as fh:
			for line in fh:
				try:
					r = json.loads(line)
				except Exception:
					continue
				if r.get("status") == "sent":
					sent_recipients.append(r["to"])
	if not sent_recipients:
		raise frappe.ValidationError("No successful recipients in results; refusing to mark sent")

	first = rows[0]
	msg = message_from_bytes(base64.b64decode(first["message_b64"]), policy=policy.default)
	html = msg.get_body(preferencelist=("html",)).get_content()

	doc = frappe.get_doc(
		{
			"doctype": "Communication",
			"communication_medium": "Email",
			"sent_or_received": "Sent",
			"subject": msg["Subject"],
			"content": html,
			"sender": meta["sender"],
			"recipients": ", ".join(sent_recipients),
			"reference_doctype": "Email Campaign",
			"reference_name": meta["email_campaign"],
			"email_template": meta["email_template"],
			"communication_date": now_datetime(),
		}
	).insert(ignore_permissions=True)
	frappe.db.commit()

	campaign = frappe.get_doc("Campaign", meta["campaign"])
	for row in campaign.campaign_schedules:
		if row.email_template == meta["email_template"]:
			row.db_set("sent_at", now_datetime())
			break
	frappe.db.commit()
	return doc.name


class SmtpConnection:
	"""One authenticated SMTP session, owned by a single sending thread."""

	def __init__(
		self,
		account_name: str = "Glia",
		host: str | None = None,
		port: int | None = None,
		user: str | None = None,
		password: str | None = None,
		use_tls: bool = True,
	):
		self.account_name = account_name
		self.host = host
		self.port = port
		self.user = user
		self.password = password
		self.use_tls = use_tls
		self._server = None
		self._session = None
		self._count = 0

	def connect(self):
		if self.host:
			session = smtplib.SMTP(self.host, self.port or 587, timeout=60)
			if self.use_tls:
				session.starttls(context=ssl.create_default_context())
			if self.user:
				session.login(self.user, self.password or "")
			self._session = session
			return
		account = frappe.get_doc("Email Account", self.account_name)
		self._server = account.get_smtp_server()
		self._session = self._server.session

	def send(self, msg: EmailMessage):
		if self._session is None:
			self.connect()
		self._session.send_message(msg)  # type: ignore[union-attr]
		self._count += 1
		if self._count >= RECONNECT_AFTER:
			self.close()
			self.connect()

	def close(self):
		try:
			if self._session:
				self._session.quit()
		except Exception:
			pass
		self._session = None
		self._server = None
		self._count = 0


def _load_plan(plan_path: str) -> tuple[dict, list[dict]]:
	meta_path = str(Path(plan_path).with_suffix(Path(plan_path).suffix + ".meta.json"))
	meta = json.loads(Path(meta_path).read_text(encoding="utf-8"))
	rows = []
	with open(plan_path, encoding="utf-8") as fh:
		for line in fh:
			rows.append(json.loads(line))
	return meta, rows


def _still_eligible(email: str, group: str) -> bool:
	if _globally_unsubscribed(email):
		return False
	row = frappe.db.get_value(
		"Email Group Member", {"email_group": group, "email": email}, "unsubscribed"
	)
	return row == 0


def send_plan(
	plan_path: str,
	confirm: str,
	concurrency: int = DEFAULT_CONCURRENCY,
	limit: int | None = None,
	result_path: str | None = None,
	smtp_host: str | None = None,
	smtp_port: int | None = None,
	smtp_user: str | None = None,
	smtp_password: str | None = None,
	respect_unsubscribes: bool = True,
	sender_factory=None,
	record: bool = False,
) -> dict:
	"""Send a plan. Refuses unless ``confirm='YES'``.

	``smtp_host`` and ``sender_factory`` exist only for local tests/sinks. With
	no overrides this uses the real Email Account and will deliver mail.
	"""
	if confirm != "YES":
		return {
			"sent": 0,
			"failed": 0,
			"skipped": 0,
			"refused": "pass confirm='YES' to send",
		}

	meta, rows = _load_plan(plan_path)
	if limit:
		rows = rows[: int(limit)]
	skipped = 0
	if respect_unsubscribes:
		group = frappe.db.get_value("Email Campaign", meta["email_campaign"], "recipient")
		kept = [r for r in rows if _still_eligible(r["to"], group)]
		skipped = len(rows) - len(kept)
		rows = kept
	else:
		skipped = 0

	result_path = result_path or str(Path(plan_path).with_suffix(".results.jsonl"))
	already_sent = set()
	if Path(result_path).exists():
		with open(result_path, encoding="utf-8") as fh:
			for line in fh:
				try:
					r = json.loads(line)
				except Exception:
					continue
				if r.get("status") == "sent":
					already_sent.add(cstr(r.get("to")).lower())
	if already_sent:
		before = len(rows)
		rows = [r for r in rows if cstr(r["to"]).lower() not in already_sent]
		skipped += before - len(rows)

	result_lock = threading.Lock()
	work: queue.Queue = queue.Queue()
	for row in rows:
		work.put(row)

	sent = 0
	failed = 0
	started = time.time()
	stop = threading.Event()
	site_name = getattr(frappe.local, "site", None) or os.environ.get("FRAPPE_SITE", "asset.glia.org")

	def worker():
		nonlocal sent, failed
		# Frappe locals are thread-local: each sending thread needs its own
		# connection before it can resolve the Email Account.
		try:
			frappe.init(site=site_name, sites_path=".")
			frappe.connect()
		except Exception:
			pass
		factory = sender_factory or SmtpConnection
		conn = factory() if sender_factory else factory(
			host=smtp_host,
			port=smtp_port,
			user=smtp_user,
			password=smtp_password,
		)
		while not stop.is_set():
			try:
				row = work.get_nowait()
			except queue.Empty:
				break
			msg = message_from_bytes(base64.b64decode(row["message_b64"]), policy=policy.default)
			# The plan is rendered at T-90; stamp the real send time instead of
			# freezing the render-time Date header into the delivered message.
			try:
				msg.replace_header("Date", formatdate(localtime=True))
			except KeyError:
				msg["Date"] = formatdate(localtime=True)
			ok = False
			err = None
			for attempt in range(2):
				try:
					conn.send(msg)
					ok = True
					break
				except Exception as exc:
					err = str(exc)[:300]
					try:
						conn.close()
					except Exception:
						pass
					try:
						conn = factory() if sender_factory else factory(
							host=smtp_host,
							port=smtp_port,
							user=smtp_user,
							password=smtp_password,
						)
					except Exception as exc2:
						err = f"{err} | reconnect: {exc2}"[:300]
						time.sleep(0.5)
			with result_lock:
				if ok:
					sent += 1
				else:
					failed += 1
				with open(result_path, "a", encoding="utf-8") as out:
					out.write(
						json.dumps(
							{
								"to": row["to"],
								"message_id": row.get("message_id"),
								"status": "sent" if ok else "failed",
								"error": err,
								"at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
							}
						)
						+ "\n"
					)
				if (sent + failed) % 100 == 0:
					print(
						f"sent={sent} failed={failed} skipped={skipped} "
						f"elapsed={time.time() - started:.0f}s",
						flush=True,
					)
		try:
			conn.close()
		except Exception:
			pass
		try:
			frappe.destroy()
		except Exception:
			pass

	threads = max(1, int(concurrency))
	with ThreadPoolExecutor(max_workers=threads) as pool:
		futures = [pool.submit(worker) for _ in range(threads)]
		for future in futures:
			future.result()

	result = {
		"sent": sent,
		"failed": failed,
		"skipped": skipped,
		"seconds": round(time.time() - started, 1),
		"results": result_path,
	}
	if record and failed == 0 and sent:
		result["communication"] = record_step_sent(plan_path, result_path)
	return result


# ---------------------------------------------------------------------------- cli


def _main(argv=None):
	parser = argparse.ArgumentParser(description="Parallel direct-SMTP campaign sender")
	sub = parser.add_subparsers(dest="cmd", required=True)

	p = sub.add_parser("plan", help="render messages to a plan file (does not send)")
	p.add_argument("--email-campaign", required=True)
	p.add_argument("--template", required=True)
	p.add_argument("--out", required=True)
	p.add_argument("--limit", type=int, default=None)
	p.add_argument("--sender", default=DEFAULT_SENDER)

	p = sub.add_parser("preview", help="show a few messages from a plan")
	p.add_argument("--plan", required=True)
	p.add_argument("--n", type=int, default=3)

	p = sub.add_parser("send", help="send a plan; requires --confirm YES")
	p.add_argument("--plan", required=True)
	p.add_argument("--confirm", required=True)
	p.add_argument("--concurrency", type=int, default=DEFAULT_CONCURRENCY)
	p.add_argument("--limit", type=int, default=None)

	args = parser.parse_args(argv)
	frappe.init(site=os.environ.get("FRAPPE_SITE", "asset.glia.org"), sites_path=".")
	frappe.connect()

	if args.cmd == "plan":
		print(json.dumps(plan(args.email_campaign, args.template, args.out, args.limit, args.sender), indent=2))
	elif args.cmd == "preview":
		print(json.dumps(preview(args.plan, args.n), indent=2))
	elif args.cmd == "send":
		print(
			json.dumps(
				send_plan(args.plan, args.confirm, concurrency=args.concurrency, limit=args.limit),
				indent=2,
			)
		)


if __name__ == "__main__":
	_main()
