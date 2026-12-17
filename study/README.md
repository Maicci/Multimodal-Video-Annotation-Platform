# Local study and recovery guide

Use this configuration on an access-controlled workstation with encrypted
storage. It builds the React client, serves it and FastAPI on the same loopback
port, and runs a separate CPU worker. PostgreSQL and the media volume are
private to the Compose project. The [development stack](../test-space/README.md)
uses shared test credentials and must only handle synthetic data.

## Install from a clean checkout

Use Docker Compose with support for `up --wait`, Python 3.10+ and a POSIX shell.
Run these commands from the repository root.

```sh
python3 study/init.py
docker compose --env-file study/.env -f study/compose.yaml up --build --wait
```

The first command creates a private, ignored file and refuses to replace it.
Read the generated administrator login in a private editor. Store the file in
approved secret storage. Never paste the rendered Compose configuration into
a ticket. The database and app passwords are set at first initialization.
Changing the file alone will not rotate an existing account's password.

Open [the study app](http://127.0.0.1:8180) and check [API health](http://127.0.0.1:8180/api/health).
Use separate browser profiles on the workstation for each role. Sign out after
each session. This configuration has no public endpoint or TLS termination.
Remote participant access requires a separately secured deployment.

Upload a generated MP4 first. Check playback and analysis, assign the clip,
save and reopen a segment, submit, review and download both exports.
Allow time for the first model downloads. Record the revision, operating
system, browser version, viewport, outcome and any failed stage. Stop with
`docker compose --env-file study/.env -f study/compose.yaml stop`.
Use the same project name and credentials to restart.

The generated `STUDY_DB_PASSWORD` is URL-safe. Keep that format if provisioning
it manually. The app and worker use the restricted `study_app` database role.
Optional settings are `STUDY_PORT` (8180) and `STUDY_WHISPER_MODEL` (tiny).
External summarization is disabled by default. Only configure
`STUDY_LLM_ENDPOINT`, `STUDY_LLM_MODEL` and, if required, `STUDY_LLM_API_KEY`
for a provider approved to receive those transcripts. Recreate the app after
changing configuration. An administrator must request the summary separately.

## Run the study

1. Confirm the permitted ChaLearn track, file list, participant access, retention
   and redistribution terms before importing clips. Keep the roster, assignment
   register and results outside the checkout in restricted storage.
2. Before the session, select about 10 shared clips and about 10 additional
   individual clips per annotator. Give each clip a stable code. Record its
   source filename, application video ID, group, assigned participant codes,
   session slot and outcome. Check for duplicate assignments and missing clips.
3. Rehearse recovery with test media. Use a separate, fresh Compose project for
   the actual study. Create individual accounts, approve the appropriate roles
   and record the instructions used. Assign every shared clip to every annotator
   and each individual clip to its designated annotator.
4. In the first session, annotate independently. Use the same interval for both
   descriptions, describe silence where relevant and save a whole-video summary.
   Record skips, time taken, overlapping sessions and usability issues. In the
   second session, review submissions, return unclear work with a reason and
   verify resubmissions. Reviewers must leave independent drafts private.
5. Freeze changes during export. Record actual counts, submission revisions,
   filters and exclusions. Compare the shared-set report with submitted data.
   Retain only permitted examples. Keep synthetic rehearsals separate from
   participant results.

## Back up an idle project

Complete active uploads, saves and processing jobs first. Tell participants to
sign out. Use an encrypted destination outside this repository. This example
uses the default project. Supply the original `-p` name if you used another.
Run the block in a fresh shell and keep the path printed by `mktemp`.

```sh
set -eu
umask 077
backup=$(mktemp -d "$HOME/annotation-backup.XXXXXXXX")
echo "$backup"
study_stack() { docker compose --env-file study/.env -f study/compose.yaml "$@"; }
study_stack stop app worker
study_stack exec -T db pg_dump -U study_app -d annotation -Fc > "$backup/database.dump"
study_stack run --rm -T --no-deps app tar -C /workspace/storage/videos -cf - . > "$backup/media.tar"
(cd "$backup" && shasum -a 256 database.dump media.tar > SHA256SUMS)
study_stack up --wait
```

Stopping both writers keeps the dump and media consistent. If a command fails,
keep the last good backup, restart the original stack with `study_stack up --wait`
and repeat into a new directory. Preserve the matching app revision and
credentials separately. The model cache can be rebuilt.

## Restore to a new project

Use a **new, unused** project name and the matching code and database credentials.
Generate a separate signing key so the copy rejects sessions and playback
tokens from the original project. Keep the key private for this rehearsal.
Only restore trusted backups. Checksums detect corruption, not malicious
changes. Set `backup` to the saved directory if using another shell.

```sh
set -eu
(cd "$backup" && shasum -a 256 -c SHA256SUMS)
recovery_key=$(python3 -c 'import secrets; print(secrets.token_hex(48))')
recovery_stack() { STUDY_JWT_KEY="$recovery_key" STUDY_PORT=8181 docker compose --env-file study/.env -p annotation-recovery -f study/compose.yaml "$@"; }
recovery_stack build app worker
recovery_stack up --wait db
recovery_stack run --rm -T --no-deps app sh -ec 'cd /workspace/storage/videos; test -z "$(ls -A)"; tar -xf -' < "$backup/media.tar"
recovery_stack exec -T db pg_restore -U study_app -d annotation --single-transaction --no-owner --no-acl < "$backup/database.dump"
recovery_stack up --wait
```

Sign in on [the recovery port](http://127.0.0.1:8181). Compare source playback,
timeline boundaries, assignments, submitted text, review history, analysis
outputs and both exports with the pre-backup references. Exclude only the
generation timestamp when comparing equivalent JSON downloads. If anything
differs, stop the recovery project and investigate while retaining the original
project and backup. Never restore over the running study. Stop the copy with
`recovery_stack stop` after verification. Its volumes still contain study data,
so apply the same access and retention controls as for the original.
