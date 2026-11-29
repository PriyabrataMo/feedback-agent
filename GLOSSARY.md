# Showbug delivery

How Showbug's code becomes something that runs in an **Environment**: what is built, how it is numbered, and how it is put in front of users.

## Language

**Build**:
A complete, unchangeable snapshot of the app (API and web together) made from one commit, normally on `main`. It runs unchanged in every **Environment** it is allowed into.
_Avoid_: release, artifact, version, bundle

**Branch build**:
A **Build** made from a branch other than `main`, to try that branch out. It may run only in dev.
_Avoid_: preview, feature build

**Build number**:
The whole number (1, 2, 3, ...) that names a **Build**. It only goes up, and no two **Builds** share one.
_Avoid_: version, release number, tag

**Environment**:
One of the three places a **Build** runs: dev, preprod or prod. Each has its own data, secrets and addresses.
_Avoid_: stage, stack, instance

**Deploy**:
Making a chosen **Build** the one that serves an **Environment**.
_Avoid_: release, ship, push

**Promotion**:
A **Deploy** to prod of a **Build** that has already passed in preprod.
_Avoid_: release

**Rollback**:
A **Deploy** of a **Build** older than the one the **Environment** runs now.
_Avoid_: revert, downgrade
