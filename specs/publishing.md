# Social publishing specification

Status: implementation complete for the documented application behavior and simulated-provider tests. Live account, app-review, provider-response and audiovisual acceptance remain manual acceptance steps. A preparation, approved attempt, uploaded draft or scheduled remote object is not a publication unless the provider returns a confirmed publication state.

## Core invariants

- Every channel and platform is disabled by default. A user must classify the audience, select a connected destination, choose the content-specific platform settings and explicitly approve the exact saved metadata and artifact.
- The worker rechecks channel state, configuration revision, fixed destination, account identity, OAuth scopes, media integrity, media checks, global pause and channel pause before each remote write.
- Credentials, OAuth callback values where relevant and resumable upload session data are encrypted with Windows DPAPI for the current user and are excluded from API responses and logs.
- SQLite is authoritative for preparations, approvals, schedules, upload attempts, transitions, notifications and uncertainty. Restart recovery never guesses a successful paid or remote write.
- An interrupted or ambiguous remote write becomes `outcome_unknown` or `manual_action_required`. It is never replayed automatically. The user must reconcile or inspect the provider before creating another attempt.
- Only platform-confirmed responses can set `published` or provide a canonical public URL. Missing IDs, URLs, timestamps or statistics remain unknown rather than being invented.
- Source media and audit trails are immutable. Technical derivatives are separate verified artifacts and do not imply platform acceptance.
- Platform synthetic-media declarations are metadata, not an on-screen AI disclosure. The requested watermark and narration subtitles remain in the video.

## Account authorization and channel mapping

The settings UI supports official YouTube, Facebook Page and TikTok connections. Each integration uses an application-specific configuration revision. Replacing credentials disconnects existing accounts. Local disconnect does not necessarily revoke the provider grant. A channel mapping is valid only while its account identity, state, scopes and application revision still match. A mapping visible after disconnection is evidence of past configuration, not current authorization.

Automatic publishing from new production events is available only for YouTube and Facebook. Automatic TikTok publishing is intentionally unavailable because the implemented TikTok flow creates a creator-inbox draft and leaves final posting controls to the creator.

Facebook Pages may be connected through the existing OAuth callback flow or through a direct Page Access Token obtained from the official Graph API Explorer. The direct method requires no redirect URI, public HTTPS callback, external hosting or public backend. The backend validates `/me?fields=id,name`, `/debug_token`, PAGE identity, application identity, scopes, granular Page targets, token expiration, data-access expiration when available and publishing capability. It stores tokens and application secrets with DPAPI. User tokens, mismatched Pages and invalid or expired tokens are rejected.

Multiple Pages are independent destinations even when they share one Meta application. A fixed token expiration is required to calculate an expiration date; `expires_at=0` or an omitted value is stored as `unknown` and is never treated as permanent. A repeating background monitor revalidates directly connected Pages without replaying publication work. It distinguishes expired/invalid tokens, data-access expiration, revoked or restricted permissions, unavailable publishing capability and temporary Graph API failures. Alerts are deduplicated in the application and use the existing opt-in Telegram notification delivery. Automatic token refresh is not implemented because Meta does not expose a supported Page-token refresh operation for this flow; replacement is explicit.

## YouTube

### Authorization and execution

The installed-app OAuth flow requests read access, upload access when enabled, and the management scope `https://www.googleapis.com/auth/youtube.force-ssl` when requested. The returned channel is verified with `channels.list(mine=true)`. A refresh token is stored encrypted. Approval failures return a specific Spanish cause, including missing channel audience classification, incomplete media verification, changed metadata and destination review. Real-provider validation, test-user status, Google verification and quota behavior remain manual acceptance items.

### Authorization request contract

`POST /api/integrations/youtube/authorize` accepts a strict JSON object containing only `upload` and `manage` booleans. The Angular client selects one explicit mode and serializes only the capability fields needed by that mode:

| Mode | Request body | Requested scopes |
| --- | --- | --- |
| Read-only | `{}` | `youtube.readonly` |
| Publishing | `{"upload":true}` | `youtube.readonly`, `youtube.upload` |
| Publishing and remote management | `{"upload":true,"manage":true}` | `youtube.readonly`, `youtube.upload`, `youtube.force-ssl` |

`manage` is the opt-in for the `force-ssl` management scope needed to modify or cancel remote schedules. It does not describe local scheduling and does not replace publishing permission, so `manage:true` without `upload:true` is rejected. Unknown fields are rejected rather than ignored. Strict Pydantic validation remains enabled. These payloads do not accept, return or overwrite application credentials; credentials continue to use the write-only credential endpoint.

The resumable upload protocol validates upload-session hosts, rejects redirects, freezes the artifact hash, metadata revision, destination, audience and synthetic-media declaration, and serializes remote operations. A lost response becomes `outcome_unknown`; resumption requires a status read with a trustworthy offset. A lost session-creation response requires manual review.

### Scheduling and remote management

A user can approve an exact attempt for local five-minute scheduling, native YouTube scheduling or immediate upload. Native scheduling uses `privacyStatus=private` and `status.publishAt`; `scheduled_remote` is recorded only when YouTube returns a processed private video with the same timestamp. The app does not assume that a requested time guarantees the final public instant.

`PUT /api/publishing/youtube-attempts/{id}/remote-schedule` changes or cancels a confirmed remote schedule after explicit confirmation and an optimistic `expected_at` check. It requires management permission and preserves the video's other status properties. Cancellation sets a future `publishAt` to `null` and keeps the video private. A new time must be future and at least five minutes ahead. An ambiguous request is persisted as `outcome_unknown` and is not replayed; the UI tells the user to inspect YouTube Studio.

A local pause does not cancel a remote schedule already accepted by YouTube. Local schedule cancellation and rescheduling apply only before local execution. Status monitoring uses `videos.list`, bounded checks and backoff. Optional account consent allows the existing status response's statistics to be stored as raw observations; declining or disconnecting deletes them. Retention cleanup starts at 29 days and runs while the service is online.

## Facebook Reels

Requirements were rechecked on 2026-12-09 against the official [Meta Reels publishing guide](https://developers.facebook.com/docs/video-api/guides/reels-publishing/) (HTTP 200). The guide documents `POST /{page_id}/video_reels`, the `rupload.facebook.com/video-upload` host, start/upload/finish phases, Unix `scheduled_publish_time`, `video_state` values `DRAFT`, `SCHEDULED` and `PUBLISHED`, boolean `is_ai_generated`, the Page permissions and media requirements, and the limit of 30 API-published Reels per Page in a moving 24-hour period. The implementation follows these requirements and also applies the documented 10-minute to 29-day scheduling window.

The official Page OAuth flow verifies the Page identity, granular targets and content-create permission. The Reel adapter implements start, host-validated `rupload` transfer and finish phases with a maximum of 30 finishes per Page in 24 hours. A known interrupted transfer may resume only after a status response confirms an offset. An unknown finish without a reliable status is not retried. Scheduled and published states require matching provider confirmation.

Directly authenticated Pages use the same durable Reel attempts, explicit approval records, channel scheduling, duplicate protection, upload reconciliation, notifications and uncertainty handling as OAuth Pages. Before every remote write the worker revalidates the Page token and connection state; an invalid, expired or restricted destination blocks publication. Graph API confirms a published Reel only when its publishing status says `published`. A public URL is stored only when Meta returns an HTTPS `permalink_url` on an approved Facebook host; otherwise the URL remains unknown.

Successful token validation does not guarantee public Reel eligibility. The Meta application still needs the required access level, permissions and app review for the target audience and Page. The Page account must retain the task that allows content creation. Current Reels publishing uses the official `video_reels` start/upload/finish flow in Graph API `v27.0`, with Meta's scheduling window and rate-limit rules. These are external Meta requirements; the application cannot grant them or infer approval from a token alone.

Facebook supports local scheduling, native scheduling and explicit draft/public/cancel-local workflows as implemented. The Graph API flow used here does not offer verified remote cancellation of an already accepted Reel schedule, so the application does not invent remote cancel or reschedule semantics. A local pause does not alter an accepted Meta schedule. Such changes require Meta or another provider-authorized management workflow and are an external manual operation.

## TikTok

### Authorization

The TikTok integration uses the official Desktop Login Kit with OAuth 2.0 and PKCE. Sandbox and Production are separate application records with independent DPAPI-protected client keys and secrets. The registered redirect is `http://127.0.0.1:8765/api/auth/tiktok/callback`; the callback path is fixed and the loopback port must match the running backend (8765 by default); the backend also accepts an existing HTTPS callback without user information, query or fragment. The authorization URL includes a random one-use state and `code_challenge_method=S256`. TikTok expects the PKCE challenge as the lowercase hexadecimal SHA-256 digest of the verifier, not base64. The verifier is encrypted until the code is exchanged.

The loopback callback validates state and the exact configured redirect before exchanging the authorization code with `code_verifier`. State records are persisted and consumed once; they expire after ten minutes. The backend stores the returned `open_id`, token metadata, partial scope grant, profile and statistics. The configured scope pool contains only `user.info.basic`, `user.info.profile`, `user.info.stats`, `video.list` and optional `video.upload`. A partial grant keeps the account connected and exposes only the capabilities actually authorized; upload remains unavailable without `video.upload`.

Access and refresh tokens are encrypted with DPAPI. Access tokens are short-lived and are refreshed immediately before use when near expiry. Refresh-token rotation is persisted atomically with optimistic checks. An invalid or expired refresh grant moves the account to `reconnect_required` without deleting the audit record. Replacing credentials disconnects accounts only in that environment. Disconnect attempts official token revocation with a bounded request and always clears local tokens; an unconfirmed remote revocation is reported distinctly. Multiple accounts and channels are independent.

### Display API

`GET /api/integrations/tiktok/accounts/{open_id}` reads account identity, profile and available statistics through the official Display API. `GET .../videos` lists published videos only when `video.list` was granted. Missing permissions, access-token failures, provider errors and network failures return sanitized unavailable states rather than fabricated data or secrets. Returned statistics are provider observations, not guaranteed publication performance.

### Inbox draft upload

For a TikTok preparation with a selected connected account, the worker checks the publication and attempt revision, publishing settings revision, selected account, scopes, metadata revision, source hash, derivative relationship and required media checks. The unrelated channel visual revision is not part of upload authorization; a real destination, settings or metadata change still requires reauthorization. The observed upload asset is the verified TikTok derivative when one exists, otherwise the original. The API requires files supported by the provider documentation and at least the applicable media checks. The worker also enforces the documented minimum upload size and chunk rules.

The upload starts with `POST /v2/post/publish/inbox/video/init/`, transfers sequential bounded chunks to the returned upload session and polls `POST /v2/post/publish/status/fetch/`. Durable states cover `reserved`, `starting`, `session_ready`, `sending_chunk`, `transferring`, `awaiting_status`, `processing`, `awaiting_user`, `published`, `failed`, `outcome_unknown` and `cancelled`.

`SEND_TO_USER_INBOX` maps to `awaiting_user` and publication state `manual_action_required`: the draft exists in TikTok, but the user must finish title, controls, disclosure decisions and publishing inside TikTok. `PUBLISH_COMPLETE` is the only TikTok response that maps to `published`; no public URL is fabricated. Starting, each chunk, status checks and cancellation are explicit actions. A saved manual reminder and original/derivative download remain available as fallbacks and do not imply an upload.

An uncertain start or chunk is persisted as `outcome_unknown` and is not retried automatically. TikTok does not expose a trustworthy chunk offset for every interrupted transfer, so manual inspection of the creator inbox and account is required before another attempt. The service must be running and online for remote calls; local reminders and profile validation may also require it.

## Automatic scheduling and analytics

## Publication center and authorization

The Angular **Publicaciones** screen is the operational center for every prepared destination. It lists completed exports that can still be prepared, pending authorizations, scheduled publications, active transfers, processing items, confirmed publications, failures, cancellations and TikTok drafts awaiting user completion. Filters cover channel, platform, account, state and creation date. Each destination is an independent persisted record; selecting several platforms produces several records that can diverge in text, schedule and outcome.

`GET /api/publishing/exports` discovers final exports from the existing project registry (`proyecto.json` with `status=completed`, preferring a verified `postproduction/*.mp4` with manifest, then `final/*.mp4`). `POST /api/publishing/publications/prepare` creates proposals for selected platforms from an existing export. It validates the channel, enabled platform, connected destination and readable artifact, computes the artifact SHA-256, and is idempotent per channel/project/platform/artifact while a non-cancelled record exists. Historical exports are never regenerated, and no publication happens during preparation. The same endpoint backs the actions on completed video cards and the video studio.
`GET /api/publishing/channels/{channel}/destinations` reports, per platform, whether a destination is enabled, preparable, has an account and is execution-ready, with a Spanish reason otherwise. `GET /api/publishing/exports` includes those destinations so the publication center and completed video cards only offer platforms that are enabled. Every enabled platform is preparable even without a linked account, because historical exports frequently predate account connection: the proposal is created first and execution stays blocked until a destination is linked and authorized. TikTok remains preparable for manual export without an upload account.

Destination accounts can be linked after preparation. `GET /api/publishing/accounts?channel=` lists connected, publication-capable YouTube channels, Facebook Pages and TikTok accounts, including the channel's current destination per platform. `PUT /api/publishing/publications/{id}/account` with `{account_id, confirmed:true}` validates that the account belongs to the publication's platform, is connected and has the required scope (YouTube upload, Facebook `publishing_ready`, TikTok upload), then updates the publication account, destination name, configuration revision and publication revision in one transaction. It deletes any existing automatic channel authorization, clears the stored authorization and recomputes the deterministic schedule recommendation. Existing authorizations therefore become invalid and a new authorization is required. Publication execution still requires the channel destination and the publication account to match, as enforced by every adapter.

Each platform has an explicit mode: `MANUAL`, `APPROVAL_REQUIRED` (default for new channels) or `AUTOMATIC`. `AUTOMATIC` remains a separate capability that requires the existing `automatic` consent flag and is available only for YouTube and Facebook; existing `automatic=true` settings keep their meaning. No mode change silently grants automatic publication.

Authorization is a separate, immutable snapshot stored in `publication_authorizations`: platform, account, artifact hash, metadata revision and digest, configuration revision, requested visibility, schedule intent, source and timestamp. `POST /api/publishing/publications/{id}/authorize` requires `confirmed=true`, a finished metadata analysis and an unchanged destination. Editing metadata, replacing the account or changing channel settings invalidates the snapshot; `publish-now`, `schedule` and retry re-check both the authorization and the current channel configuration before any remote write.

Execution reuses the existing adapters, durable attempts and persistent scheduler: `publish-now`, `schedule` (recommended or custom time in the channel timezone), `cancel-publication`, `retry-publication` and `tiktok-start`. Media is inspected and cached by artifact hash before a remote write. TikTok only creates a creator-inbox draft; successful upload is never stored as `published`. Ambiguous remote results stay `outcome_unknown` and are never retried automatically. Jobs run outside GPU production and survive restarts through SQLite state.
The lifecycle emits deduplicated notifications for authorization accepted, scheduled, started (`uploading`), confirmed, failed, account authorization expired and TikTok completion required, shared by the app bell and Telegram delivery.

## Generation-time metadata proposals

When a production completes, each created publication starts with `analysis_state='pending'` under the local agent and is enriched in the background by `backend/publishing_agent.py`; manually prepared historical exports use the same path. The agent reads the platform, editorial snapshot, channel revision, `historia.txt` and scene metadata (including `narration_es`/`narration` when present), so proposals are available even when no production job exists. It requests a platform-optimized title (maximum 100 characters), description (maximum 5000 characters) and hashtags from the configured local Ollama model, with length and format guidance for YouTube search, Facebook Reels caption and TikTok short hook. Invalid or failed model output falls back to a deterministic proposal built only from the video title, channel description/theme and a bounded story excerpt, so a prepared publication never has an empty description or hashtag list. It never fabricates facts, cites analytics or grants publication. Text remains editable and human review is required.

## Telegram interactive authorization

The existing Telegram pairing and verified-recipient checks remain authoritative. When a video is ready, `telegram_publication.propose_video` sends an HTML message with the channel, title, destinations, proposed metadata, recommended times and authorization state, plus an official Bot API inline keyboard: **Autorizar y programar**, **Publicar ahora**, **Seleccionar plataformas**, **Ver video**, **Posponer** and **Rechazar**.

Each message carries an opaque token bound to a persisted proposal and its publication records, expiring after 72 hours. Callbacks are accepted only when the sender and chat match the verified recipient; stale, replayed or unauthorized callbacks are answered and ignored. Every action shows an explicit confirmation step with video, destination accounts, visibility and scheduling intent before `publication_center` is called. Callback processing is idempotent by Telegram callback ID, and the original message is edited with the result. Video preview is offered only on explicit request and only while the file fits Telegram's upload limit; local paths, credentials and tokens are never exposed. The bot uses local long polling (`getUpdates`), so no public hosting is required, and a background manager dispatches the ready outbox and processes updates.

Manual copy delivery is available from the publication center and the TikTok fallback. `POST /api/publishing/publications/{id}/telegram-video` verifies the persisted export hash, sends the exact artifact with `sendVideo` only to the paired private recipient and refuses files above 49 MiB. `POST /api/publishing/publications/{id}/telegram-text` sends title, description and hashtags as an independent plain-text `sendMessage` without `parse_mode`, so the text can be copied without formatting loss; long text is split into bounded chunks. Neither endpoint exposes local paths, credentials or tokens.

Automatic YouTube and Facebook preparation applies deterministic channel days, windows, interval, daily maximum, horizon, pause and account-scoped occupied times. Confirmed provider publication times are preferred over requested times; when absent, the confirmation observation is a conservative boundary. Near-current slots use a local upload path. Later slots use a supported native schedule when available.

YouTube automatic scheduling now uses persisted analytics when a sample exists. `backend/analytics_schedule.py` reads only `publication_metric_observations` already stored for published videos on the same YouTube account. It requires at least three distinct published videos with `viewCount`. Counts are grouped by the configured weekday and hour, ranked by median views, with median likes and comments used only to break view ties. The result remains subject to windows, horizon, daily caps, spacing and occupied times.

If the sample is insufficient or no compatible future slot exists, scheduling falls back to the existing deterministic heuristic. The automatic queue persists `recommendation_basis`, `analytics_sample`, `analytics_from` and `analytics_to`. The publication rationale and UI identify whether analytics or the fallback produced the time. This is an observed association, not evidence of causality and not a performance guarantee. No periodic statistics collection or new audience metric is created by the scheduler.

## UI, events and notifications

The Publicaciones screen lists persisted records, validates and previews media, edits revision-checked metadata and provides platform-specific actions. The calendar distinguishes recommendations, local schedules, remote schedules, confirmed publications and manual reminders in the channel time zone. It does not invent dates.

The localhost-only publication WebSocket replays durable state events from a cursor. The UI refreshes persisted state while preserving unsaved edits and their original metadata revision, and ignores out-of-order refresh responses. Successful video production creates one deduplicated in-app completion notification even when no publishing platform is enabled. Telegram delivery remains opt-in and requires a verified private recipient; an uncertain Telegram delivery is not retried automatically.

## Manual acceptance checklist

These checks require real apps, accounts and human review; they are not covered by the implementation tests:

1. Authorize a YouTube account with upload and management scopes. Verify channel identity, quota behavior, a private native schedule, a remote reschedule and a remote cancellation that leaves the video private. Confirm that a lost management response displays `outcome_unknown` and is not retried.
2. Configure Sandbox and Production separately, confirm the registered `http://127.0.0.1:8765/api/auth/tiktok/callback`, and complete Desktop Login Kit with PKCE. Verify partial scopes, token rotation, expiration, Display API reads, revocation and reconnect behavior.
3. In TikTok, test a short upload below 5 MiB, a payload above 5 MiB that exercises multiple chunks, and the largest account-compatible source intended for use. Verify processing, arrival in the creator inbox, completion in TikTok and `PUBLISH_COMPLETE`.
4. Simulate or observe an interrupted TikTok start and interrupted chunk. Confirm that the app reports uncertainty, does not replay automatically, and instructs the user to inspect the provider.
5. Confirm that `SEND_TO_USER_INBOX` still shows publication as incomplete and that no public URL is displayed without provider confirmation.
6. Store at least three distinct YouTube publications with valid `viewCount` observations. Confirm the scheduler shows the sample and measurement period, uses the analytics result when a compatible slot exists, and falls back explicitly when it does not.
7. Confirm median views rank slots and likes/comments only break ties. The acceptance reviewer must treat the result as association, not causation.
8. Verify that pausing local operations does not undo an accepted YouTube or Meta remote schedule, and that YouTube remote cancellation/rescheduling is performed only through its explicit management flow.
9. Confirm that Facebook Reels does not show an invented remote-cancel action. If remote management is required, perform it through Meta or another provider-authorized workflow and reconcile the app state.
10. Review the complete video, audio, watermark and narration subtitles for every platform. Verify platform eligibility, review status, account restrictions, disclosure choices and final publication in the provider UI.

## Official references

- [YouTube videos: `status.publishAt`](https://developers.google.com/youtube/v3/docs/videos#status.publishAt)
- [YouTube `videos.list`](https://developers.google.com/youtube/v3/docs/videos/list)
- [TikTok Desktop Login Kit](https://developers.tiktok.com/docs/en/login-kit-desktop)
- [TikTok OAuth user access token management](https://developers.tiktok.com/docs/en/oauth-user-access-token-management)
- [TikTok Display API overview](https://developers.tiktok.com/docs/en/display-api-overview)
- [TikTok user access token management](https://developers.tiktok.com/doc/oauth-user-access-token-management/)
- [TikTok upload video initialization](https://developers.tiktok.com/doc/content-posting-api-reference-upload-video/)
- [TikTok media transfer](https://developers.tiktok.com/doc/content-posting-api-media-transfer-guide/)
- [TikTok video status](https://developers.tiktok.com/doc/content-posting-api-reference-get-video-status/)
- [Meta Reels publishing](https://developers.facebook.com/docs/video-api/guides/reels-publishing/)
- [Meta Graph API user and Page identity](https://developers.facebook.com/docs/graph-api/reference/user/)
- [Meta debug token](https://developers.facebook.com/docs/graph-api/reference/debug_token/)
- [Meta permissions reference](https://developers.facebook.com/docs/permissions/)
- [Meta Graph API Explorer](https://developers.facebook.com/tools/explorer/)
- [Telegram Bot API](https://core.telegram.org/bots/api)

## Authorization revision consistency (2026-12-13)

The publishing settings row is channel-wide and its revision changes when any publication preference changes. A publication prepared before that change keeps its original `configuration_revision` for audit purposes, but the latest authorization must be bound to the current settings revision. `authorize()` therefore refreshes `configuration_revision` and increments `publication_revision` atomically before inserting the new immutable snapshot. `verify_authorization()` also compares the snapshot and the publication row against the current settings revision, so a settings change invalidates earlier approvals even when no destination change occurred. Scheduling and immediate publication never adopt a changed configuration silently: they return a Spanish reauthorization message instead.

Platform errors are translated through each adapter's `approval_error()` map so the UI never receives a raw provider decision as English text.

## Telegram video delivery (2026-12-13)

Manual video previews use the official Bot API `sendVideo` multipart upload with an explicit filename and `video/mp4` content type. The local limit is 50,000,000 bytes, the Bot API's decimal 50 MB limit. Telegram HTTP status and sanitized `description` values are mapped to actionable Spanish messages for oversized files, unsupported formats, unavailable chats and invalid bot tokens. Raw tokens, local paths and provider payloads are never returned. Callback-driven video previews reuse the same artifact-hash verification as manual previews.
