app_name = "campaign_personalise"
app_title = "Campaign Personalise"
app_publisher = "Glia"
app_description = "Per-recipient personalisation for ERPNext Email Campaigns"
app_email = "info@glia.org"
app_license = "mit"

# Replace the Email Queue controller. The stock Email Campaign pipeline renders the
# Email Template once against the Email Group and then reuses that body for every
# recipient; we re-render each queued message against its own Contact instead.
override_doctype_class = {
	"Email Queue": "campaign_personalise.overrides.email_queue.PersonalisedEmailQueue",
}
