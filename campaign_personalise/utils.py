import frappe


def get_config() -> dict:
	"""Return this app's site configuration (`campaign_personalise` in site_config.json)."""
	config = frappe.conf.get("campaign_personalise") or {}
	if isinstance(config, str):
		config = frappe.parse_json(config)
	return config
