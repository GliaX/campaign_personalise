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

# Steps with an explicit Send At time are sent by the app's own scheduler, so
# users are not limited to whole-day offsets from the campaign start.
scheduler_events = {
	"cron": {
		"*/5 * * * *": [
			"campaign_personalise.tasks.send_due_campaign_steps",
			"campaign_personalise.parallel_tasks.prepare_parallel_plans",
			"campaign_personalise.parallel_tasks.send_due_parallel_steps",
		],
	}
}

doc_events = {
	"Campaign": {
		"validate": "campaign_personalise.overrides.campaign.validate_campaign",
	},
}
