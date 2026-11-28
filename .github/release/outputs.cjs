// semantic-release plugin. Once a release is published it writes the version and tag to the GitHub Actions
// step outputs, which the `release` job in .github/workflows/deploy.yml hands to the prod deploy.
// A run that publishes nothing writes nothing. Outside Actions (no GITHUB_OUTPUT) it does nothing.
const { appendFileSync } = require("node:fs");

module.exports = {
  success(_pluginConfig, { nextRelease }) {
    const file = process.env.GITHUB_OUTPUT;
    if (!file) return;
    appendFileSync(
      file,
      `version=${nextRelease.version}\ntag=${nextRelease.gitTag}\n`,
    );
  },
};
