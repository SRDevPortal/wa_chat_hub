# Junk Lead Monitoring

Open **WA Chat Hub ? WA AI Policy Bundle ? Junk Lead Monitoring** in the bundle assigned to the channel account. Separate company bundles can have different rules and outcomes. Channels sharing a bundle share its configuration.

## Settings

The main section contains exactly these controls:

- Enable junk monitoring (off by default).
- Messages to check (the latest conversation messages, default 10).
- What counts as a junk lead?
- Examples of junk.
- Do not mark as junk.
- Status when junk is detected (an existing CRM Lead Status).
- Update lead disposition (off by default).
- Lead disposition field and disposition value, displayed when disposition updates are enabled.

The disposition selector supports existing editable Data, Select, and Link fields declared in CRM Lead metadata, including differently named fields. Select the company's actual disposition field. System fields, status, hidden/read-only fields, table fields and raw database columns are excluded. Enabling disposition updates requires a valid field and value. Disabling them preserves the existing disposition, and works without a disposition field.

Advanced settings contain minimum customer messages, confidence threshold, processing delay, request timeout, retries and notification duration. Numeric controls have finite resource bounds. The monitor reuses the channel's existing AI provider selection and provider character budgets. It skips classification if the complete rules and evidence cannot fit those budgets; it does not truncate exclusions. There is no separate monitoring provider, custom notice text, character/token limit or cache-duration control.

## Processing

1. Enabling stores an internal new-lead cutoff in the bundle. Only leads created from then onward qualify, irrespective of starting status. There is no activation-date control. Disabling stops the process; enabling again starts a new eligibility period.
2. After an inbound customer message commits, the monitor checks the channel's bundle and linked lead. It does not add a conversation-relink trigger, site-wide lead scan or scheduler task.
3. A background worker reads at most the configured number of recent messages in chronological order. Replies provide context; only customer messages count toward the minimum. Already available text is reused without transcribing or indexing attachments.
4. AI classifies junk intent from the configured rules, examples and exclusions. Exclusions take precedence. The AI cannot choose field values, send replies, invoke tools or change routing. Unclear, failed, non-junk or insufficient-confidence responses make no change.
5. Before saving, the worker reloads the settings and lead. Disabled/revised settings, a changed bundle or linked lead, a newer customer message, or a concurrent lead edit invalidate the result.
6. The configured status and optional disposition are validated again, including existing status/disposition-master dependencies. They save together using WA Chat Hub?s configured AI read/write grants and existing safe AI save helper, with normal CRM validation and hooks. Agent ownership restrictions do not govern this authorized background save; human users? access rules and notice read permissions remain unchanged. A successful junk update also sets the existing CRM Lead score and conversation score to zero in the same transaction. A failure rolls back the outcome and score changes. Matching outcomes skip another save and duplicate notice. Editing settings alone does not rewrite leads.
7. After a successful commit, a notice appears below Status in Desk and CRM: ?AI identified this lead as junk. Status changed to X; disposition changed to Y.? With disposition updates disabled it says only ?AI identified this lead as junk. Status changed to X.? Values come from the saved document, not AI output or editable notice text.
8. Under **Advanced**, check **Keep AI change notice indefinitely** to hide the hours field and remove automatic expiry for new notices. Uncheck it to use the saved duration (1 to 168 hours, default 24). Existing notices keep the timer they had when created. Changing the saved outcome hides the notice. Unrelated edits do not hide them. Read permission is required. Notices live in Redis, so clearing Redis removes them without changing lead fields or eligibility.

## Zero score for the configured junk outcome

After a successful monitor update, the CRM Lead score and chat score are zero. This follows the configured target status, including company names such as Not Qualified; it does not depend on a literal Junk status. No extra switch or score setting is added because zero is the explicitly requested behavior.

Subsequent scoring reads the current lead status under a row lock and keeps eligible new leads at zero while monitoring is enabled and their status matches the channel bundle's target. This status-based rule also covers an eligible lead manually placed in the same configured status; it requires no saved AI-classification flag. Disabling monitoring or changing the lead to another status restores the usual scoring behavior on the next scoring event. Existing temperature bands determine the temperature during normal score synchronization.

## Database, performance and migration

All implementation source stays in WA Chat Hub. Only configuration fields are added to the existing WA AI Policy Bundle. No new monitoring tables, CRM Lead fields, database/vector indexes, AI classifications, transcript copies, reason records or historical backfill are added. The hidden cutoff and revision are bundle configuration metadata.

At runtime, the authorized business writes are CRM Lead status, its existing lead_score, and, when enabled, the chosen existing disposition field. The existing conversation lead_score is synchronized to zero as well. Normal CRM saves may also update modified timestamps, existing status history and records produced by existing app hooks. These behaviors are preserved.

Disabled monitoring performs no history scans or AI calls. The enabled-bundle registry is cached. Enabled workers use bounded reads and Redis reservations to combine repeated triggers. Database locks cover only the final recheck/save, never the AI request. Notice misses are Redis-only, and the UI does not poll. Existing AI service-user permissions and the configured WA AI worker queue apply.

Normal Frappe schema synchronization installs the settings. Unconfigured sites remain disabled; migration does not classify messages or change historical leads. There is no fallback target named Junk. Sites lacking disposition fields can migrate and use status-only mode. As with normal Frappe schema synchronization, removed fields from an earlier implementation may retain unused physical columns for rollback compatibility; they are absent from active metadata and the settings UI. No destructive column cleanup is performed.

## Verification and local deployment note

Tests cover the finalized settings layout, separate bundles, differently named fields, missing/removed options, dependencies, status-only preservation, atomic saves, strict classification, bounds, retries, new-lead eligibility, stale-result checks, notices and disabled behavior. An isolated full migration and real-database tests verify normal saves, validation rollback, notices after commit, duplicate avoidance and disabling. AI decisions are mocked in database tests; no patient messages are sent to a model.

Normal CRM save hooks require valid worker queues. Initial verification found New Assignement System pointing to an unregistered `lead_assignment_short` queue. The administrator subsequently changed its queue settings to the existing `short` queue. Live verification then classified a conversation and saved the configured Junk outcome successfully, with its post-commit notice. No other app source or bench worker configuration was changed for this correction. Monitoring is controlled by the administrator's bundle setting.
