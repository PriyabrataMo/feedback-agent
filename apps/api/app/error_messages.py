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
    "invalid_retention": "Retention must be a whole number of days from 7 to 365, or null for the default.",
    "confirmation_mismatch": "Type the organisation's slug to confirm deleting it.",
    "last_owner": "An organisation needs at least one owner.",
    "already_member": "That person is already a member.",
    "invite_email_mismatch": "This invite was sent to a different email address. Sign in with that account.",
    "org_limit": "This account has reached the number of organisations it can belong to.",
    "project_limit": "This organisation has reached its project limit.",
    "key_limit": "This project has reached its limit of active keys. Revoke one first.",
    "no_active_key": "This project has no active SDK key. Create one first.",
    "invite_limit": "Too many invites are pending. Revoke one first.",
    "member_limit": "This organisation has reached its member limit.",
    "token_limit": "This organisation has reached its limit of active API tokens. Revoke one first.",
    "view_limit": "You have reached the limit of 30 personal views, or the organisation its 30 shared ones. Delete one first.",
    "view_owner_only": "Only the person who made this view can change it. An admin can delete a shared view or take it off the shared list.",
    "too_many_destinations": "This project has reached its limit of integrations.",
    "too_many_connections": "This organisation has reached its limit of connections.",
    "invalid_kind": "Choose linear or github.",
    "connection_mismatch": "That connection is for a different provider.",
    "connection_unavailable": "That connection needs to be reconnected first.",
    "connection_changed": "That connection was changed at the same moment. Try again.",
    "session_not_ended": "The session has not ended yet. Try again once the recording is over.",
    "summary_pending": "The report is still being summarised. Try again in a moment.",
    "destination_unavailable": "That destination is paused or needs reconnecting. Resume or reconnect it first.",
    "issue_limit": "This session has reached its limit of issues sent to trackers.",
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
    "invalid_view": "The view's filter or body is not valid. See `field` and `allowed` for what is accepted.",
    "invalid_view_name": "A view name must be 1 to 60 characters.",
    "invalid_email": "Enter a valid email address.",
    "invalid_role": "A role must be viewer, member, admin or owner.",
    "invalid_origins": "Each origin must look like https://app.example.com (scheme, host, optional "
    "port, no path), and a project holds at most 50.",
    "invalid_limits": "A limit is not a whole number inside the range the platform allows.",
    "invalid_status": "That status is not valid here.",
    "invalid_project": "That project does not exist in this organisation.",
    "invalid_triage": "Triage must be new, triaged, in_progress, resolved or ignored.",
    "invalid_assignee": "The assignee must be a member of this organisation, or null for nobody.",
    "invalid_priority": "Priority must be urgent, high, medium or low, or null for none.",
    "invalid_ids": "Send between 1 and 100 valid session ids.",
    "invalid_events": "Events must be a non-empty list of supported event names.",
    "invalid_scopes": "Scopes must be a non-empty list of known scope names.",
    "invalid_expiry": "The expiry (expiresInDays) must be a whole number from 1 to 365.",
    "invalid_cursor": "The cursor is not one this API issued. Start again without it.",
    "invalid_url": "The page address must be an http or https URL with a host, like https://app.example.com/.",
    "invalid_fields": "A name in the fields list is not a session field. Use names from `allowed`, "
    "separated by commas.",
    "invalid_state": "The authorisation attempt expired or did not start here. Start it again.",
    "invalid_code": "The authorisation code is missing or too long.",
    "invalid_api_key": "Provide the API key.",
    "invalid_token": "Provide the access token.",
    "invalid_repo": "A repository must look like owner/name.",
    "invalid_destination": "Choose one of this project's active Linear or GitHub destinations.",
    "invalid_issue_title": "The issue title must be 1 to 200 characters.",
    "invalid_issue_body": "The issue body must be 1 to 20,000 characters.",
    "invalid_installation": "The GitHub installation id is not valid.",
    "invalid_comment": "A comment must be 1 to 4,000 characters of text.",
    "invalid_mentions": "Mentions must be user ids of members of this organisation, at most 20.",
    "invalid_time": "atMs must be a whole number of milliseconds from the start of the recording, 0 or more.",
    # signing a machine in through a browser (the CLI's device-code login; RFC 8628 names where there is one)
    "authorization_pending": "The person has not approved this sign-in yet. Keep polling at the interval.",
    "slow_down": "You are polling too fast. Wait at least the time in Retry-After between polls.",
    "access_denied": "The person refused this sign-in.",
    "expired_token": "This sign-in code has expired. Start a new sign-in.",
    "invalid_device_code": "That device code is not valid, or it was already used. Start a new sign-in.",
    "already_decided": "This sign-in request was already approved or denied.",
    "invalid_org": "Choose an organisation you own or administer.",
    "invalid_client_name": "The client name must be text.",
    # integrations
    "provider_refused": "The provider rejected the credentials.",
    "provider_unavailable": "The provider could not be reached. Try again shortly.",
    "setup_incomplete": "Finish setting this integration up before turning it on.",
    "github_install_pending": "The GitHub App installation is waiting for an owner's approval.",
    "github_app_not_configured": "The GitHub App is not configured on this server.",
    "linear_oauth_not_configured": "Linear sign-in is not configured on this server.",
    "nothing_to_import": "There is nothing to import.",
    "webhook_bad_url": "The webhook URL is not a valid URL.",
    "webhook_https_required": "The webhook URL must use https.",
    "webhook_unresolvable": "The webhook host does not resolve.",
    "webhook_private_address": "The webhook URL points at a private or internal address.",
    # the documentation tools
    "invalid_docs_path": "The path must be a docs page of this site: /docs/install, install, or the page's full URL.",
    "docs_page_not_found": "There is no such docs page. `allowed` lists the pages, and search_docs finds one by topic.",
    "docs_unavailable": "The documentation could not be reached just now. Try again shortly.",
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
