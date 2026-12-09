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

The installed-app OAuth flow requests read access, upload access when enabled, and the management scope `https://www.googleapis.com/auth/youtube.force-ssl` when requested. The returned channel is verified with `channels.list(mine=true)`. A refresh token is stored encrypted. Real-provider validation, test-user status, Google verification and quota behavior remain manual acceptance items.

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

The TikTok integration uses Login Kit for Web with `user.info.basic` and `video.upload`. The user supplies the client key, client secret and an existing HTTPS callback URL without user information, query or fragment. The OAuth URL uses a random one-use state that expires after ten minutes. The user pastes the complete callback URL; the backend verifies the exact configured URL, state and code, exchanges the token and verifies the returned `open_id` and profile before storing a connected account.

Access and refresh tokens are encrypted with DPAPI. Access tokens are short-lived and are refreshed immediately before use when near expiry. Refresh-token rotation is persisted atomically with optimistic checks. Replacing the TikTok application, disconnecting, or a remote revoked token makes the account unusable until authorization is repeated.

### Inbox draft upload

For a TikTok preparation with a selected connected account, the worker checks that the channel revision, platform settings, account, scopes, metadata revision, source hash, derivative relationship and required media checks still match. The observed upload asset is the verified TikTok derivative when one exists, otherwise the original. The API requires files supported by the provider documentation and at least the applicable media checks. The worker also enforces the documented minimum upload size and chunk rules.

The upload starts with `POST /v2/post/publish/inbox/video/init/`, transfers sequential bounded chunks to the returned upload session and polls `POST /v2/post/publish/status/fetch/`. Durable states cover `reserved`, `starting`, `session_ready`, `sending_chunk`, `transferring`, `awaiting_status`, `processing`, `awaiting_user`, `published`, `failed`, `outcome_unknown` and `cancelled`.

`SEND_TO_USER_INBOX` maps to `awaiting_user` and publication state `manual_action_required`: the draft exists in TikTok, but the user must finish title, controls, disclosure decisions and publishing inside TikTok. `PUBLISH_COMPLETE` is the only TikTok response that maps to `published`; no public URL is fabricated. Starting, each chunk, status checks and cancellation are explicit actions. A saved manual reminder and original/derivative download remain available as fallbacks and do not imply an upload.

An uncertain start or chunk is persisted as `outcome_unknown` and is not retried automatically. TikTok does not expose a trustworthy chunk offset for every interrupted transfer, so manual inspection of the creator inbox and account is required before another attempt. The service must be running and online for remote calls; local reminders and profile validation may also require it.

## Automatic scheduling and analytics

Automatic YouTube and Facebook preparation applies deterministic channel days, windows, interval, daily maximum, horizon, pause and account-scoped occupied times. Confirmed provider publication times are preferred over requested times; when absent, the confirmation observation is a conservative boundary. Near-current slots use a local upload path. Later slots use a supported native schedule when available.

YouTube automatic scheduling now uses persisted analytics when a sample exists. `backend/analytics_schedule.py` reads only `publication_metric_observations` already stored for published videos on the same YouTube account. It requires at least three distinct published videos with `viewCount`. Counts are grouped by the configured weekday and hour, ranked by median views, with median likes and comments used only to break view ties. The result remains subject to windows, horizon, daily caps, spacing and occupied times.

If the sample is insufficient or no compatible future slot exists, scheduling falls back to the existing deterministic heuristic. The automatic queue persists `recommendation_basis`, `analytics_sample`, `analytics_from` and `analytics_to`. The publication rationale and UI identify whether analytics or the fallback produced the time. This is an observed association, not evidence of causality and not a performance guarantee. No periodic statistics collection or new audience metric is created by the scheduler.

## UI, events and notifications

The Publicaciones screen lists persisted records, validates and previews media, edits revision-checked metadata and provides platform-specific actions. The calendar distinguishes recommendations, local schedules, remote schedules, confirmed publications and manual reminders in the channel time zone. It does not invent dates.

The localhost-only publication WebSocket replays durable state events from a cursor. The UI refreshes persisted state while preserving unsaved edits and their original metadata revision, and ignores out-of-order refresh responses. Successful video production creates one deduplicated in-app completion notification even when no publishing platform is enabled. Telegram delivery remains opt-in and requires a verified private recipient; an uncertain Telegram delivery is not retried automatically.

## Manual acceptance checklist

These checks require real apps, accounts and human review; they are not covered by the implementation tests:

1. Authorize a YouTube account with upload and management scopes. Verify channel identity, quota behavior, a private native schedule, a remote reschedule and a remote cancellation that leaves the video private. Confirm that a lost management response displays `outcome_unknown` and is not retried.
2. Authorize a TikTok application approved for the required scopes, register the exact HTTPS callback and complete Login Kit. Disconnect and reauthorize separately to verify error handling.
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
- [TikTok Login Kit for Web](https://developers.tiktok.com/doc/login-kit-web/)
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
