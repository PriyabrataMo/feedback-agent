/** What the provider's redirect back to the dashboard said, by the `notice` it was sent back with. */
export const NOTICES: Record<string, string> = {
  connected: "Connected. Choose where reports should go.",
  invalid_state: "That sign-in link expired or was already used. Start again.",
  provider_refused: "The provider refused the connection.",
  provider_unavailable: "The provider did not answer. Try again in a minute.",
  github_install_pending:
    "A GitHub organisation owner must approve the installation first.",
};
