"""
The sentence that goes with each error code in `{"error": {"code", "message"}}`.

`code` is the contract: a stable snake_case word a program can branch on. `message` is for the person or agent
reading a log, so it says what is wrong and, where there is one, what to do. It never repeats anything the
client sent or anything a server-side exception said: the text here is fixed.

A code with no entry gets a sentence for its status instead. tests/test_error_messages.py keeps this table in
step with the codes the application raises.
"""

from typing import Final

MESSAGES: Final[dict[str, str]] = {
    # who you are, and what that allows
    "unauthenticated": "The credentials are missing, invalid, expired or revoked. Send a valid API "
    "token as 'Authorization: Bearer sbp_...'.",
    "forbidden": "Your role in this organisation does not allow that.",
    "insufficient_scope": "This API token does not have the scope this endpoint needs.",
    "session_required": "This needs a signed-in user, not an API token.",
    "owner_required": "Only an owner can do that.",
    "org_suspended": "This organisation is suspended.",
    "account_disabled": "This account is disabled.",
    "account_conflict": "This Google account does not match the one linked to that email address.",
    "invalid_credentials": "That email or password is not right.",
    "google_not_configured": "Google sign-in is not configured on this server.",
    "google_unavailable": "Google sign-in is unavailable right now. Try again shortly.",
    "google_email_unverified": "Google has not verified that email address.",
    # the state of things
    "not_found": "Not found, or you do not have access to it.",
    "method_not_allowed": "That HTTP method is not allowed on this path.",
    "unsupported_media_type": "Send the body as application/json.",
    "conflict": "The request conflicts with the current state.",
    "slug_taken": "That name is taken. Choose another.",
    "invalid_retention": "Retention must be 10, 15, 30, 45, 60 or 90 days. For longer, contact support.",
    "invalid_period": "The period must be a month, written YYYY-MM.",
    "confirmation_mismatch": "Type the organisation's slug to confirm deleting it.",
    "last_owner": "An organisation needs at least one owner.",
    "already_member": "That person is already a member.",
    "invite_email_mismatch": "This invite was sent to a different email address. Sign in with that account.",
    "org_limit": "This account has reached the number of organisations it can belong to.",
    "project_limit": "This organisation has reached its project limit.",
    "key_limit": "This project has reached its limit of active keys. Revoke one first.",
    "no_active_key": "This project has no active SDK key. Create one first (createProjectKey).",
    "invite_limit": "Too many invites are pending. Revoke one first.",
    "member_limit": "This organisation has reached its member limit.",
    "token_limit": "This organisation has reached its limit of active API tokens. Revoke one first.",
    "view_limit": "There are 30 saved views of this kind already: 30 personal ones per person and 30 shared "
    "ones per organisation. Delete one first.",
    "view_owner_only": "Only the person who saved this view can change it. An admin may delete it or stop "
    "sharing it.",
    "too_many_destinations": "This project has reached its limit of integrations.",
    "too_many_connections": "This organisation has reached its limit of connections.",
    "invalid_kind": "Choose linear or github.",
    "connection_mismatch": "That connection is for a different provider.",
    "connection_unavailable": "That connection needs to be reconnected first.",
    "connection_changed": "That connection was changed at the same moment. Try again.",
    "idempotency_in_progress": "A request with this Idempotency-Key is still running. Retry shortly.",
    "idempotency_key_reused": "This Idempotency-Key was already used for a different request.",
    # the request itself
    "invalid": "The request is not valid. Check the body and the parameters.",
    "bad_json": "The request body is not valid JSON.",
    "bad_request": "The request could not be understood.",
    "too_large": "The request body is too large.",
    "invalid_idempotency_key": "Idempotency-Key must be 1 to 128 letters, digits or . _ : -",
    "invalid_name": "A name must be 1 to 120 characters (80 for a token name).",
    "invalid_label": "A label must be 1 to 80 characters.",
    "invalid_email": "Enter a valid email address.",
    "invalid_role": "A role must be viewer, member, admin or owner.",
    "invalid_origins": "Each origin must look like https://app.example.com (scheme, host, optional "
    "port, no path), and a project holds at most 50.",
    "invalid_limits": "A limit is not a whole number inside the range the platform allows.",
    "invalid_status": "That status is not valid here.",
    "invalid_project": "That project does not exist in this organisation.",
    "invalid_events": "Events must be a non-empty list of supported event names.",
    "invalid_scopes": "Scopes must be a non-empty list of known scope names.",
    "invalid_expiry": "The expiry (expiresInDays) must be a whole number from 1 to 365.",
    "invalid_cursor": "The cursor is not one this API issued. Start again without it.",
    "invalid_state": "The authorisation attempt expired or did not start here. Start it again.",
    "invalid_code": "The authorisation code is missing or too long.",
    "invalid_api_key": "Provide the API key.",
    "invalid_token": "Provide the access token.",
    "invalid_repo": "A repository must look like owner/name.",
    "invalid_installation": "The GitHub installation id is not valid.",
    # signing a machine in through a browser (the CLI's device-code login; RFC 8628 names where there is one)
    "authorization_pending": "The person has not approved this sign-in yet. Keep polling at the interval.",
    "slow_down": "You are polling too fast. Wait at least the time in Retry-After between polls.",
    "access_denied": "The person refused this sign-in.",
    "expired_token": "This sign-in code has expired. Start a new sign-in.",
    "invalid_device_code": "That device code is not valid, or it was already used. Start a new sign-in.",
    "already_decided": "This sign-in request was already approved or denied.",
    "invalid_org": "Choose an organisation you own or administer.",
    "invalid_client_name": "The client name must be text.",
    "invalid_triage": "Triage must be new, triaged, in_progress, resolved or ignored (or open, in a filter).",
    "invalid_priority": "Priority must be urgent, high, medium or low, or null to clear it.",
    "invalid_assignee": "The assignee must be the user id of a member of this organisation (or me or none, in a filter).",
    "invalid_ids": "Send ids as a list of 1 to 100 session ids.",
    "invalid_view": "A view's filter takes only project, status, triage, assignee, priority, range, q and "
    "order, each with a value the sessions list accepts.",
    "invalid_view_name": "A view's name must be 1 to 60 characters.",
    "invalid_comment": "A comment must be 1 to 4,000 characters.",
    "invalid_time": "The time (atMs) must be a whole number of milliseconds from 0 to 3,600,000, or null.",
    "invalid_mentions": "Mentions must be at most 20 user ids, each a member of this organisation.",
    "invalid_preferences": "Send one or more of newReport, highSeverity, failingDeliveries and "
    "mentions, each true or false.",
    "invalid_slack_url": "Use a Slack incoming-webhook URL, like https://hooks.slack.com/services/...",
    "invalid_min_severity": "The minimum severity (minSeverity) must be any or high.",
    # integrations
    "provider_refused": "The provider rejected the credentials.",
    "provider_unavailable": "The provider could not be reached. Try again shortly.",
    "setup_incomplete": "Finish setting this integration up before turning it on.",
    "not_a_tracker": "Only a Linear or GitHub integration can send a test issue.",
    "github_install_pending": "The GitHub App installation is waiting for an owner's approval.",
    "github_app_not_configured": "The GitHub App is not configured on this server.",
    "linear_oauth_not_configured": "Linear sign-in is not configured on this server.",
    "nothing_to_import": "There is nothing to import.",
    "webhook_bad_url": "The webhook URL is not a valid URL.",
    "webhook_https_required": "The webhook URL must use https.",
    "webhook_unresolvable": "The webhook host does not resolve.",
    "webhook_private_address": "The webhook URL points at a private or internal address.",
    # the service
    "storage_unavailable": "The recordings could not be reached, so nothing was deleted. Try again shortly.",
    "rate_limited": "Too many requests. Wait for the time in Retry-After, then retry.",
    "busy": "The server is busy. Try again shortly.",
    "unavailable": "The service is temporarily unavailable. Retry shortly.",
    "internal": "Something went wrong on our side.",
}

_BY_STATUS: Final[dict[int, str]] = {
    400: "The request could not be understood.",
    401: MESSAGES["unauthenticated"],
    403: MESSAGES["forbidden"],
    404: MESSAGES["not_found"],
    405: MESSAGES["method_not_allowed"],
    409: MESSAGES["conflict"],
    413: MESSAGES["too_large"],
    415: MESSAGES["unsupported_media_type"],
    422: MESSAGES["invalid"],
    429: MESSAGES["rate_limited"],
    503: MESSAGES["unavailable"],
}


def message_for(code: str, status: int) -> str:
    """The sentence for `code`, or for `status` when the code has none of its own."""
    return (
        MESSAGES.get(code)
        or _BY_STATUS.get(status)
        or (MESSAGES["internal"] if status >= 500 else "The request failed.")
    )
