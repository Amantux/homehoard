# Release gate

Every push to `main` runs CI, bumps the version and publishes
`ghcr.io/amantux/homehoard:<version>` and `:latest`, which every add-on install
picks up at its next update. Two controls keep one bad merge from reaching
everyone unreviewed. Both need a one-time owner setting; the repository cannot
switch them on itself.

## 1. Approve publishing with the `release` environment

The `docker-build`, `merge-manifest` and `release` jobs in
`.github/workflows/ci.yml` declare `environment: release`. GitHub creates that
environment on first use with no rules, so until you configure it **nothing
changes**: releases publish automatically, as before.

To turn the gate on: repository **Settings > Environments > release**, then add
**Required reviewers** (you) and/or a **Wait timer**. From then on a push to
`main` still runs the tests and bumps the version, then pauses before any image
is built or published until a reviewer approves. Each of the three jobs asks
for approval (the build has one job per architecture); GitHub lets you approve
all pending ones in a single click.

## 2. Require status checks on `main`

**Settings > Branches** (or **Rules > Rulesets**): require the CI/CD test jobs
(Backend tests, Configuration contract, Container smoke, ...) to pass before
merging, and allow the release bot to bypass for its version-bump commit.

The scheduled workflow `.github/workflows/branch-protection-check.yml` runs
weekly and fails when `main` has no required status checks, so the setting
cannot silently stay off. It only reads; it changes no setting.
