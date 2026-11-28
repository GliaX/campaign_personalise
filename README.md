# Campaign Personalise

Per-recipient personalisation for **ERPNext Email Campaigns**.

ERPNext renders campaign emails once, against the *Email Group*, and reuses that body for every recipient. The result: `{{ doc.first_name|default('Friend', true) }}` becomes **"Dear Friend,"** for the whole list — even though every recipient has a Contact with a real name.

This app fixes that by re-rendering each queued campaign email against its own **Contact**, just before the email enters the queue.

Stock: `Dear Friend,` — with this app: `Dear Anna,`

## Why this happens (the bug)

In `erpnext/crm/doctype/email_campaign/email_campaign.py`, `send_mail()` does roughly:

```python
doc = frappe.get_doc(campaign_for, recipient)       # e.g. Email Group
context = {**doc.as_dict(), "doc": doc}

subject = frappe.render_template(email_template.subject, context)
content = frappe.render_template(email_template.response_, context)

frappe.sendmail(recipients=recipient_list, subject=subject, content=content, ...)
```

An Email Group has only `name` and `title` — no `first_name` — so `doc.first_name` is undefined, the `default` filter fires, and one rendered message goes to the entire list. There is no per-recipient merge in the stock pipeline.

## How this app fixes it

The app overrides the **Email Queue** controller (`override_doctype_class`). Campaign emails are queued with `reference_doctype = "Email Campaign"` and a `communication` that stores the `email_template`; for each such queue row the app:

1. looks up the recipient's Contact (`Contact Email` → `Contact`),
2. renders the template subject and body with `{**contact.as_dict(), "doc": contact}` so both `{{ doc.first_name }}` and `{{ first_name }}` work,
3. replaces `<!--unsubscribe_url-->` with a **signed, per-recipient unsubscribe URL** (avoiding Frappe's quoted-printable placeholder substitution, which can soft-wrap the marker),
4. rewrites the stored MIME message (subject, HTML part, text part),
5. adds standards-compliant **`List-Unsubscribe`** and **`List-Unsubscribe-Post:
   List-Unsubscribe=One-Click`** headers, served by the app's own
   `campaign_personalise.api.unsubscribe_one_click` endpoint (Frappe's built-in
   verifier rejects POST, so its endpoint cannot be used for one-click),
6. disables Frappe's own unsubscribe footer for that queue row.

Because it hooks the queue rather than the scheduler, it works regardless of worker ordering and needs no monkey-patching of ERPNext.

## Requirements

- Frappe / ERPNext **v15 or v16** (needs `Client`-side `Email Queue` fields listed below; tested against ERPNext 16.30.0 / Frappe 16.29.0).
- Campaign emails sent through the standard Email Campaign scheduler, so the queue row carries `reference_doctype = "Email Campaign"` and a Communication with `email_template`.

## Installation

```bash
bench get-app https://github.com/GliaX/campaign_personalise
bench --site your.site install-app campaign_personalise
```

## Configuration

Optional values for templates that use organisation placeholders. Add to `site_config.json`:

```json
"campaign_personalise": {
  "organization_name": "Glia",
  "organization_address": "123 Example St, Toronto, ON",
  "disclaimer": "You are receiving this email because you support our work."
}
```

These map to `{{ OrganizationName }}`, `{{ OrganizationAddress }}`, and `{{ Disclaimer }}` in the template context. `{{ UnsubscribeLink }}` is always supplied (a signed URL for the recipient).

## Limitations

- **Schedule grid (v0.3.2):** Send At / Sent At are list-view columns,
  Send After Days is no longer mandatory, and choosing Send At fills it with -1
  automatically. Each row needs Send At or Send After Days.
- **Per-step Send At (v0.3.0):** set an exact date/time on a Campaign Email
  Schedule row; a 5-minute scheduler sends it once, then stamps **Sent At**.
  Setting Send At forces Send After Days to -1 so the daily scheduler never
  sends the step twice.
- **Send now (v0.3.0):** an Email Campaign form button lists the campaign's
  unsent steps and queues a chosen one immediately. It marks the step sent and
  disables the daily scheduler for it.
- Only queue rows created from an **Email Campaign** with a linked Communication `email_template` are personalised. Other transactional mail — including per-contact Communication loops — is untouched (and still gets no List-Unsubscribe header).
- The campaign's **Communication** record still stores one group-level rendered copy; per-recipient delivery tracking stays aggregated at the campaign level.
- Rendering happens once per recipient at queue time, so large campaigns take proportionally longer to enqueue (a few minutes for thousands of recipients).
- Emails already sitting in the queue before installing the app will keep their original content.
- Subjects are personalised too, but only if the template subject contains tokens.

## Tests

```bash
bench --site your.site run-tests --app campaign_personalise
```

## License

MIT — see `license.txt`.
