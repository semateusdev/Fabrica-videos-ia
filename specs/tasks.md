# YouTube/TikTok approval repair and Telegram copy delivery - 2026-12-12

- [x] Return specific Spanish YouTube approval errors, including the missing channel audience classification and incomplete media verification, and re-inspect exports whose media report has no checks.
- [x] Stop comparing the unrelated channel visual revision during TikTok draft authorization while keeping publication revision, settings revision, account, scopes, artifact hash, archive, application revision, media and pause checks.
- [x] Add separate **Enviar video por Telegram** and **Enviar texto y hashtags por Telegram** actions to the publication center and the TikTok manual fallback.
- [x] Verify the export hash before video delivery, enforce the 49 MiB Telegram limit, use only the paired private recipient and send title, description and hashtags as an independent plain-text message.
- [x] Add `POST /api/publishing/publications/{id}/telegram-video` and `POST /api/publishing/publications/{id}/telegram-text`.
- Evidence: `backend.tests.test_youtube_upload_service backend.tests.test_tiktok_upload_service backend.tests.test_telegram_publication` passed 17 tests; full backend discovery passed 311 tests with only the two expected DPAPI sandbox errors, and `backend.tests.test_telegram_integration` passed 3 tests outside the sandbox; Angular tests passed 43 and the production build succeeded. All provider and Telegram calls were mocked; no real content was published.

# Facebook Reel duration approval repair - 2026-12-12

- [x] Treat the documented 3-90 second Facebook Reels duration range as a passing observable check instead of an ambiguous one.
- [x] Accept legacy `unknown` Reel duration reports only when the measured duration is inside 3-90 seconds.
- [x] Return specific Spanish approval errors instead of a generic fallback.
- [x] Interpret the Facebook schedule input in the channel time zone rather than a hard-coded UTC label.
- Evidence: focused publication suites passed 75 tests; full backend discovery passed 293 with only two expected DPAPI sandbox errors; Angular tests passed 43 and the production build completed with only the pre-existing NG8107 warning. The reproduced cause was a 73-second persisted export marked `reel_duration: unknown` by the old 4-60 second rule. No Facebook request, upload or publication was made.

# Colombia period-year audit and UI diagnostics - 2026-12-12

- [x] Accept explicit years from 1 through 9999 as valid Colombia period anchors without treating durations, resolutions or measurements as dates.
- [x] Surface creative validation failures in Produccion with the affected scene detail and a clear statement that no video was generated.
- Evidence: `tests.test_colombia_creative` passed 5; `tests.test_historical_topic_pipeline tests.test_dynamic_topic_pipeline` passed 21; `backend.tests.test_backend` passed 11; frontend `production.spec.ts` passed 3 outside the sandbox. Both existing prompt traces for `cuando_bogota_tenia_tranvias_tirados_por_mulas_1884` pass the audit for all 7 scenes. No inference, paid request, model download, media change or backup was made.

# Tailscale access - 2026-12-09

- [x] Add a Tailscale-only launcher that keeps the local launcher unchanged, binds the gateway to the `100.64.0.0/10` interface, accepts explicit IP/MagicDNS origins and hosts, and starts Angular on the Tailscale address.
- [x] Preserve the loopback backend, job WebSockets, media proxying, local CORS/MagicDNS dev-server configuration and the existing LAN gateway defaults.
- Evidence: `.venv-lora\Scripts\python.exe -m unittest backend.tests.test_lan_gateway -q` passed 3 tests; full backend discovery ran 282 tests with only the 2 known sandbox DPAPI errors, and `test_telegram_integration` passed 3 outside the sandbox. `npm.cmd run build` passed; `npm.cmd run test` passed 42 tests. Real smoke test verified Angular `200`, MagicDNS Host `200`, authorized `/api/projects` with CORS, foreign origin/host `403`, and a job WebSocket snapshot on `100.93.240.27`. No inference, paid request or media change was made. Backups: `backend_backup_tailscale_20261209` and `frontend_backup_tailscale_20261209`.

# Publication account linking and per-platform metadata - 2026-12-09

- [x] Allow an existing publication to be linked to a connected destination account after preparation, including historical exports that predate social account connection, without regenerating the video.
- [x] Validate platform ownership, connection state and required permissions; update channel and publication revisions transactionally; invalidate prior authorization and automatic consent; recompute the schedule recommendation.
- [x] Expose `GET /api/publishing/accounts` and `PUT /api/publishing/publications/{id}/account`, and add the Spanish **Cuenta de destino** selector with disabled reasons to **Publicaciones**.
- [x] Make all enabled platforms preparable without an account while keeping execution blocked until a destination is linked and authorized.
- [x] Generate platform-specific suggested title, description and hashtags during the publishing analysis, for both new productions and historical exports, with a complete deterministic fallback.
- [x] Move Telegram ready-notification queueing outside the delivery write transaction to avoid the SQLite busy timeout.
- Evidence: focused publication suite passed 57 tests; `test_publication_center` passed 16; `test_project_versions` and `test_project_deletion` passed 6; Angular tests passed 42 and the production build succeeded. External APIs were mocked and no content was published.

# Video versions - 2026-12-09

- [x] Add `POST /api/projects/version` with full-flow and selected-scene modes, strict scene validation, active-source protection and Spanish errors.
- [x] Copy scene-version projects without modifying the source, preserve previous clips/finals/manifests/narration caches and reset only selected scene checkpoints.
- [x] Add a `version` worker path that resumes the copied T2V project, regenerates selected scenes, assembles the new final, verifies the delivery and preserves publication-preparation events.
- [x] Add the Angular **Nueva versión** panel in Estudio with full/scene modes, completed-scene selection, disabled explanations and Spanish status messages.
- Evidence: `.venv-lora\Scripts\python.exe -m unittest backend.tests.test_project_versions -q` passed 4 tests. Targeted Angular tests `npm.cmd run test -- --include=src/app/core/api.spec.ts --include=src/app/features/studio.spec.ts` passed 6 tests outside the sandbox. No inference, paid request, source media change or browser acceptance was performed. Backups: `backend_backup_project_versions_20261209` and `frontend_backup_project_versions_20261209`.

# Library project deletion - 2026-12-09

- [x] Add `POST /api/projects/delete` with strict channel/project validation, active-job protection, per-item results and moves to the Windows Recycle Bin instead of `proyectos/.trash/`.
- [x] Preserve project media, artifacts, jobs and financial/audit trails; the Windows Recycle Bin allows manual restoration.
- [x] Add per-card selection, select-all, single and batch deletion, Spanish confirmation, partial-failure reporting and refresh in the Angular Biblioteca.
- Evidence: `.venv-lora\Scripts\python.exe -m unittest backend.tests.test_project_deletion -q` passed 2 tests. Targeted TypeScript checking and Angular template parsing passed for the modified components. `npm.cmd run build` remains blocked by an unrelated pre-existing duplicate `accountOptions` identifier in `publications.ts`; no browser tests were run. Backups: `backend_backup_library_delete_20261209` and `frontend_backup_library_delete_20261209`.

# Publication center, authorization and Telegram - 2026-12-09

- [x] Add `backend/publication_center.py` for completed-export discovery, idempotent preparation, per-platform immutable authorization snapshots, filtering, publish-now, schedule, cancel, recoverable retry, guarded TikTok draft start and media inspection before remote writes.
- [x] Add `GET /api/publishing/channels/{channel}/destinations` and include per-platform readiness in `/api/publishing/exports` so the UI only offers preparable, execution-ready destinations with Spanish reasons.
- [x] Add explicit per-platform `MANUAL`/`APPROVAL_REQUIRED`/`AUTOMATIC` modes, defaulting new channels to `APPROVAL_REQUIRED` while preserving legacy `automatic=true` consent; guard YouTube/Facebook automatic queueing on `effective_mode() == 'AUTOMATIC'`.
- [x] Add `backend/telegram_publication.py` with official Bot API inline keyboards, opaque 72h tokens, verified sender/chat checks, two-step confirmation, idempotent callbacks, local long polling, ready outbox and explicit on-request video preview.
- [x] Rewrite the Angular **Publicaciones** feature with section tabs, filters, ready-export destinations, detail, authorization/execution confirmation and Spanish copy; add publication actions to completed library cards.
- [x] Emit deduplicated lifecycle notifications for authorization accepted, scheduled, started, confirmed, failed, account expiry and TikTok completion required.
- [x] Add acceptance tests for existing-export publication without regeneration, multi-platform independence, mode behavior, legacy consent, retry/`outcome_unknown` guards, duplicate-publish protection and TikTok-never-published.

- Evidence: `python -m unittest backend.tests.test_publication_center backend.tests.test_telegram_publication -q` passed 15 tests; full backend discovery passed (see below); `npm.cmd run test` passed 39 tests; `npm.cmd run build` passed. External providers are mocked; no real content was published.

# Current migration

- [x] Repair Spanish accent encoding in the Production, Studio and Info UI, restore ternary operators, add a Production `Errores y recuperación` panel that aggregates job errors, error events, scene diagnosis, failed scenes and safe recovery-file summaries, and polish scrollbars with pearl-green styling. Evidence: `npm.cmd run build` passed; focused Angular tests passed 4; `backend.tests.test_scene_recovery` passed 5. Browser visual acceptance remains pending. Backups: `frontend_backup_errors_scroll_20261209` and `backend_backup_errors_recovery_20261209`.

- [x] Complete TikTok Desktop Login Kit with OAuth 2.0 and PKCE. Added independent Sandbox/Production credential records, the registered `http://127.0.0.1:8765/api/auth/tiktok/callback` endpoint, persisted one-use state, TikTok hexadecimal SHA-256 PKCE, partial-scope handling, DPAPI tokens, automatic refresh/rotation, invalid-refresh reconnection, best-effort revocation, multiple accounts, dynamic channel mapping, Display API account/video/statistics reads, and the Spanish Angular environment/account/capability UI. Preserved manual publishing and the explicit creator-inbox upload with completion in TikTok. Evidence: `.venv-lora\Scripts\python.exe -m unittest backend.tests.test_tiktok_auth backend.tests.test_tiktok_upload_service -q` passed 14; full backend discovery passed 249 outside the sandbox; `npm.cmd run test` passed 34 and `npm.cmd run build` passed. All provider responses were simulated; no real account was contacted, no token or credential was read, and no video was uploaded or published. Backups: `backend_backup_tiktok_desktop_20261209` and `frontend_backup_tiktok_desktop_20261209`. Live-provider and human audiovisual acceptance remain open.

- [x] Fix the YouTube OAuth read-only HTTP 422 by making the Angular client select an explicit read, publish or manage mode and serialize only true capability fields. Backend strict validation rejects unknown fields and management without upload permission. Read-only requests use `{}` and only `youtube.readonly`; publishing uses `{"upload":true}`; management uses `{"upload":true,"manage":true}`. Facebook and TikTok empty-body authorization contracts were checked and covered. Focused integration tests passed 14, full backend discovery passed 231, Angular passed 31 and the production build passed outside the sandbox. No accounts, credentials, media or videos were changed or published.
## Social publishing completion — 2026-12-09

- [x] Complete publishing spec points 2 and 4: YouTube remote cancellation/rescheduling with YouTube management scope and uncertain-outcome protection; analytics-informed scheduling from at least three stored YouTube view observations with deterministic fallback; official TikTok Login Kit authorization; trusted-account and media validation; durable inbox-draft upload, chunk transfer, status reconciliation and explicit uncertainty handling. Focused backend tests passed 41; complete backend discovery passed 229 outside the sandbox; Angular tests passed 29 and the production bundle compiled during the test run. Simulated providers only: no public post, real social account, app review, paid request, model download or source-media change. Live-provider and audiovisual acceptance are the manual checklist in `specs/publishing.md` and `GUIA_INTEGRACIONES.md`. Backups: `backend_backup_social_points_20261209` and `frontend_backup_social_points_20261209`.

- [x] Enable explicitly authorized YouTube automation for new verified production events, with per-revision account consent, deterministic metadata grounding, persistent scheduling and revocation guards. Backend `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -q` passed 153 tests; frontend `npm.cmd run test` passed 27 and `npm.cmd run build` passed. Offline Colombia/Timo delivery checks passed without media changes. Official-provider and human audiovisual acceptance remain open.

- [x] Add durable manual TikTok reminders, verified media download, editable reminder controls and explicit calendar labels. Backend discovery passed 143 tests before the final opt-out cancellation change; `.venv-lora/Scripts/python.exe -m unittest backend.tests.test_manual_reminders backend.tests.test_publishing -q` passed 14 afterward. Frontend `npm.cmd run test` passed 26 and `npm.cmd run build` passed. No TikTok calls or posts were made; official authorization, derivatives and live acceptance remain open.

- [x] Add durable bounded read-only Facebook Reel monitoring and safe reconciliation, with restart recovery and deduplicated notifications. `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -q` passed 139 tests; frontend `npm.cmd run test` passed 25 and `npm.cmd run build` passed. Tests used simulated Meta responses; live-provider acceptance remains open.

- [x] Implement explicit guarded Facebook Reel start, transfer, finish and reconciliation with durable unknown outcomes, partial media checks, Page revalidation and local rate limits. Backend discovery passed 122 tests before the final duration adjustment; `.venv-lora/Scripts/python.exe -m unittest backend.tests.test_facebook_reels backend.tests.test_facebook_auth backend.tests.test_publishing_media -q` passed 16 afterward. Frontend `npm.cmd run test` passed 24 and `npm.cmd run build` passed. Platform responses were simulated; automated publishing and live-provider acceptance remain open.

- [x] Add guided Facebook Page OAuth configuration, encrypted Page tokens and revision-checked channel mapping. `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -q` passed 113 tests; frontend `npm.cmd run test` passed 23 and `npm.cmd run build` passed. Callback uses user-provided HTTPS infrastructure; tests used simulated Meta responses. Reels upload and real-provider acceptance remain open.

- [x] Add an actual-data publication calendar with channel-local dates and distinct schedule, publication and recommendation labels. `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -q` passed 109 tests; frontend `npm.cmd run test` passed 22 and `npm.cmd run build` passed. Backend and Angular served HTTP in isolated smoke checks; browser visual acceptance remains unavailable.

- [x] Implement explicitly approved native YouTube scheduling with private resumable upload, confirmed timestamp matching and optional background transfer. `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -q` passed 109 tests; frontend `npm.cmd run test` passed 21 and `npm.cmd run build` passed. Simulated platform responses only; remote cancellation and official account acceptance remain open.

- [x] Add bounded, restart-aware YouTube status reconciliation, confirmed-publication persistence and deduplicated notifications. `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -q` passed 103 tests; frontend `npm.cmd run test` passed 20 and `npm.cmd run build` passed. Provider responses were simulated; official account acceptance remains open.

- [x] Run production regression with local test configuration: `$env:VIDEO_FACTORY_LLM_CONFIG='llm_config.local.example.json'; .venv-lora/Scripts/python.exe -m unittest discover -s tests -q` passed 144 tests. The final focused scheduler suite passed 9 tests.

- [x] Add per-attempt, explicitly authorized local YouTube upload scheduling with persistent pause, missed-time policy, restart-safe acknowledged progress and notifications. `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -q` passed 96 tests; frontend `npm.cmd run test` passed 20 and `npm.cmd run build` passed. Provider responses were simulated; native scheduling, automatic channel publishing and real-provider acceptance remain open.

- [x] Complete the autonomous multiplatform publishing implementation, durable scheduling, official Facebook/TikTok adapters and analytics-informed YouTube scheduling. Real-provider acceptance and browser inspection are manual acceptance work, not unfinished specification work.
- [x] Add manually approved guarded YouTube resumable operations and status persistence. Backend `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -q` passed 87 tests; frontend `npm.cmd run test` passed 19 and `npm.cmd run build` passed. Simulated adapters only; no public content was posted. See PROJECT_STATUS.md for limits.

- [x] Add an explicit subnet-limited LAN gateway for the current Wi-Fi without restarting an active backend, connect frontend API/WebSocket hosts dynamically and verify local network-address access. Authentication, TLS and independent-device acceptance remain absent; see PROJECT_STATUS.md.

- [x] Fix SQLite self-lock during confirmed missing-scene retry preparation, retain checkpoint revalidation and backups, and show pending/timeout feedback. Prepared the confirmed Velitas scene 7 without submitting generation; see PROJECT_STATUS.md.

- [x] Correct ComfyUI startup to launch the actual server instead of only Comfy Desktop's home screen; verify live port, required nodes and MiniMax model listings without generation. See PROJECT_STATUS.md.

- [x] Add an explicit Comfy Desktop start action to failed production jobs and report whether port 8188 already responds; no production is automatically resumed. Backend and frontend checks passed; real Desktop startup and browser acceptance remain unverified. See PROJECT_STATUS.md.

- [x] Preserve the worker job ID across CLI argument changes so recovery failures reach the graphical job history with sanitized diagnostics; inspect the Velitas incident without replaying its unknown ComfyUI attempt. Backend regression: 44 tests passed; see PROJECT_STATUS.md. ComfyUI was unavailable and the project remains incomplete.

- [x] Give new Colombia narration a nostalgic documentary storytelling voice; verify Colombia and generic planning offline (12 tests). See PROJECT_STATUS.md.

- [x] Add explicit missing ComfyUI scene diagnosis and user-confirmed retry preparation, preserving old checkpoints and blocking active work. Backend suite: 25 passed; frontend: 10 tests and production build passed outside sandbox. Browser acceptance remains pending.

- [x] Add transactional channel identities, backup and revision history, optimistic concurrency, duplicate and nondestructive archive/restore endpoints; preserve the no-logo identity requirement.
- [x] Add a reusable direct-T2V channel path with job/project snapshots, bounded budget overrides, offline planning fixture and synthetic audio/export checks; add editable template-based channel UI and safe cover assets. See PROJECT_STATUS.md.
- [x] Add reference-I2V with validated local reference assets and compatible fixed-LoRA selection, configured provider/model choices, generic sound layers, delivery snapshots and supported subtitle/watermark controls. Offline fixtures do not establish AI-generated audiovisual quality.
- [x] Connect compatible editorial, audio, export and model settings to specialized routes while preserving Colombia's historical constraints and Timo's character/audio policy; verify defaults against isolated original-media copies.
- [ ] Complete requested resolution/aspect and character-asset options, remaining security coverage and graphical end-to-end acceptance. See `channel-registry.md` and PROJECT_STATUS.md.
- [ ] Verify square and horizontal presets with real inference and human audiovisual review when the user permits inference; installed-node options, offline workflow construction and synthetic-media assembly have been checked.
- [x] Validate nonvertical output dimensions before marking newly downloaded clips completed and during recovery; mismatched recovered clips do not trigger a new submission. See PROJECT_STATUS.md.
- [x] Show the selected channel's configured generation format in the home production form using strategy capability data. See PROJECT_STATUS.md.
- [x] Validate each generation format against its strategy when editing and enqueuing; remove unsupported formats from discovery and keep already queued snapshots unchanged. See PROJECT_STATUS.md.
- [x] Identify unavailable saved generation formats in the channel editor and require a supported selection before saving. See PROJECT_STATUS.md.
- [ ] Run graphical creation and browser acceptance and capture screenshots; the Computer Use native pipe and browser host were unavailable. Offline media integration, API restart and revision-isolation checks passed; they do not replace graphical acceptance.
- [x] Local regression: `$env:VIDEO_FACTORY_LLM_CONFIG='llm_config.local.example.json'; .venv-lora/Scripts/python.exe -m unittest discover -s tests -q` passed 126 tests; `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -q` passed 25 tests; in `frontend`, `npm.cmd run test` passed 6 tests and `npm.cmd run build` passed outside the sandbox. See PROJECT_STATUS.md for the GPU-lock retry and media evidence.
- [x] Resolve generic registered channels through the existing CLI with configured defaults and archived-channel rejection; retain legacy CLI behavior.
- [x] Apply registry snapshots and archived-channel checks to legacy CLI creation, retaining its existing scene-count and duration defaults; `.venv-lora/Scripts/python.exe -m unittest tests.test_simple_cli -q` passed 9 tests and the local-only production regression passed 128 tests (command in PROJECT_STATUS.md).
- [x] Add square and horizontal padded export profiles through the existing exporter, schema and editor; verify actual FFmpeg exports from synthetic media, source and audio integrity, API revision validation, Angular tests and production build. See PROJECT_STATUS.md.
- [x] Allow channel-specific approved audio files for inferred effect categories; verify audio-only mixing, unchanged video frames, content hashes, API validation and draft isolation. See PROJECT_STATUS.md.
- [x] Expose the existing optional historical research strategy for a supplied topic, preserve Colombia's default and recovery choice, and verify offline failure handling. See PROJECT_STATUS.md.
- [x] Connect the production form to strategy capabilities and channel defaults; reject incompatible durations in the form and queue. See PROJECT_STATUS.md.
- [x] Keep existing-project video resume independent of a later channel strategy edit; verify the original project snapshot and current revision are both recorded. See PROJECT_STATUS.md.
- [x] Add an independent narration language for new scripts, compatible voice validation and matching subtitle metadata; preserve Colombia and Timo policies. See PROJECT_STATUS.md.
- [x] Load editor strategy, input, duration and LoRA choices from the capability registry and validate them in the API; verify configured model choices and client behavior. See PROJECT_STATUS.md.
- [x] Prevent provider changes from increasing the original task's token cap when the channel has no explicit cap; test both provider directions and lower overrides. See PROJECT_STATUS.md.
- [x] Include configured task-specific provider/model pairs and reasoning levels in the channel catalog without exposing credentials or enabling remote access in local mode. See PROJECT_STATUS.md.
- [x] Correct the advertised I2V generation resolution using the existing workflow and ffprobe evidence; distinguish generation from generic assembly. See PROJECT_STATUS.md.
- [x] Clamp explicit Timo channel token limits to configured local planning limits without changing its default request. See PROJECT_STATUS.md.
- [x] Repeat current-code live API lifecycle and real restart against an isolated database without submitting production jobs. See PROJECT_STATUS.md; graphical acceptance remains open.
- [x] Add non-writing pre-save validation for new and existing channels, including legacy rules and revision conflicts, and expose it in the editor. See PROJECT_STATUS.md.
- [x] List and reuse approved cover, reference, watermark and sound assets in bounded pages, omitting changed or unsafe files; verify API pagination and editor selection. See PROJECT_STATUS.md.
- [x] Apply edited Colombia/Timo scene and duration defaults in the CLI while preserving historical CLI defaults before each field is changed; verify revision history and explicit arguments. See PROJECT_STATUS.md.
- [x] Keep default reasoning compatible with the selected configured model and clear incompatible editor choices when changing models. See PROJECT_STATUS.md.
- [x] Reflect disabled or incompatible strategies in channel availability and block new enqueue while preserving already queued snapshots. See PROJECT_STATUS.md.
- [x] Repeat offline Colombia/Timo recovery and cached postproduction checks on fresh isolated copies; verify both exports with ffprobe and full FFmpeg decode. See PROJECT_STATUS.md.
- [x] Correct T2V native resolution after checking existing clips and workflow links; distinguish it from assembly dimensions. See PROJECT_STATUS.md.
- [x] Remove the inherited `canal_misterio` CLI exception and validate generic channel duration against strategy capabilities; verify topic and story routes. See PROJECT_STATUS.md.
- [x] Repeat the latest full production regression after the recovery process stopped: 144 production tests, 36 backend tests and 13 Angular tests passed; the Angular production build passed. See PROJECT_STATUS.md.

- [x] Correct corrupted Spanish accents in the production screen and verify the Angular build and tests; see PROJECT_STATUS.md.

- [x] Correct navigation between Resources, Statistics and Settings; verify sequential navigation with Angular router tests.
- [x] Recover the `velitas_antes` narration and postproduction from its existing scenes; add safe automatic Colombia postproduction, a cancellation checkpoint and sanitized connection diagnostics. Test commands and real-media evidence are in PROJECT_STATUS.md.

- [x] Implement the first Angular frontend and backend integration; build, unit tests and API-based real-media checks are recorded in PROJECT_STATUS.md.
- [ ] Complete visual and functional browser acceptance, including all four screenshots and an actual UI-submitted postproduction job; Computer Use browser host was unavailable. See PROJECT_STATUS.md.

- [x] Inspect and record the permanent approved frontend visual reference; see `frontend-design.md` and `PROJECT_STATUS.md`.

- [x] Add the local FastAPI backend, SQLite queue and events, controlled media, and documented Angular-facing contracts; see `backend.md`.
- [x] Exercise the running server with real project metadata, range streaming, a cached offline postproduction job and WebSocket events. See `PROJECT_STATUS.md` for commands and evidence.
- [x] Test interrupted-state restart and duplicate protection; no interrupted operation was automatically replayed.
- [x] Repeat full regression after release of the GPU lock: local-only unittest discovery passed all 113 tests; see PROJECT_STATUS.md.

- [x] Implement the two-stage creative path with optional research and ledger-backed OpenRouter calls.
- [x] Run real illustrative planning for the original and five representative topics without research.
- [x] Finish and technically validate the three-scene original video and inspect executed ComfyUI histories.
- [x] Verify completed-project resume, Timo regression and active historical imports after GPU release.
- [x] Archive and remove identified inactive source, obsolete test backups and orphan bytecode; rerun the local-only suite and completed-project resume. Evidence: PROJECT_STATUS.md.
- [ ] Obtain human audiovisual quality review; automated checks cannot supply this acceptance.

- [x] Verify repository preparation with local-only unittest discovery: 107 tests passed; see PROJECT_STATUS.md.

- [x] Add per-scene cached narration, bounded timing adjustments, original-audio mixing, ducking and non-overwriting checkpoints; integrate only into Colombia delivery.
- [x] Produce and technically verify the `plazas_50` narrated video, voice samples and repeat reuse; see PROJECT_STATUS.md for commands and measured evidence.
- [ ] Human listening and audiovisual review, including assessment of original scene audio and voice choice.
- [x] Set Jorge as the configurable default voice for future Colombia deliveries; verify the default and override, and run the audio and topic pipeline tests (8 passed).

- [x] Add procedural local sound catalog, approximate Timo plans, layered audio-only delivery and normal Timo integration. Technical production and tests are recorded in PROJECT_STATUS.md.
- [ ] Human listening and synchronization review of the Timo delivery; automated measurements do not establish audiovisual quality.

- [x] Add independent offline channel postproduction, validate both real projects and preserve decoded audio and timing. See PROJECT_STATUS.md for commands, outputs and limitations.
- [ ] Human review of subtitles, branding placement, audiovisual synchronization and quality.
- [x] Burn Colombia subtitles into the picture by default, use the supplied transparent watermark in a configurable profile, and verify the real output and audio. See PROJECT_STATUS.md.
- [x] Reduce subtitle size and verify the new real export and postproduction tests. See PROJECT_STATUS.md.
- [x] Increase subtitle size slightly, split narration into short estimated-timing phrases, reduce watermark, and verify the real export. See PROJECT_STATUS.md.
- [x] Replace the original plazas disclosure wording with a shorter AI disclosure and verify the resulting media. See PROJECT_STATUS.md.
- [x] Remove the on-screen AI notice entirely at the user's request, update future assembly and verify the real export. See PROJECT_STATUS.md.

- [x] Explain local ComfyUI connection failures without exposing provider details. Backend targeted suite: 7 passed; no inference or paid request.

Minimal dashboard and D3: simplified the home by removing the decorative stage strip and softening the primary panel; production controls remain available. Scene completion is shown only when reported by the engine. Statistics now charts ledger states, job states and elapsed time from creation to final update (including queue time), using real API data and retaining numeric labels. D3 was installed. `npm.cmd run test` passed 13 tests and `npm.cmd run build` passed outside the sandbox after directory access was denied inside it. `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -p test_*.py -q` passed 36 tests. `npm.cmd audit` reported 10 moderate and 1 high vulnerability; no automated dependency fixes were applied. Browser visual acceptance remains pending. No inference, paid requests or media changes were made. Pre-change files are in `frontend_backup_minimal_20261206`.

Home production charts: each active or interrupted job now has a prominent D3 scene-completion chart when scene data is available, with per-scene status and an explicit unavailable state otherwise. Scene percentage is not overall production progress. Added a root npm start script delegating to frontend; the original frontend command remains available. `npm.cmd run test` passed 14 tests and `npm.cmd run build` passed outside the sandbox. From the root, `npm.cmd run start` reached Angular but port 4200 was already occupied; `npm.cmd run start -- -- --port 4201` started successfully and was stopped after verification. Browser visual acceptance remains pending. No inference or paid requests were made. Backups are in `frontend_backup_progress_20261206` and `frontend_backup_start_20261206`.

Home chart visibility: the live event monitor does not subscribe to interrupted jobs, so their saved scenes were missing from the home charts. Home now reads project details for active/interrupted jobs and the four latest other projects, uses live scene events when present, and displays saved scene completion otherwise. Read-only local API inspection confirmed an interrupted project had 11 saved scenes including six completed. `npm.cmd run test` passed 15 tests and `npm.cmd run build` passed outside the sandbox. Browser visual acceptance remains pending; no jobs, inference, or paid requests were submitted. Backups are in `frontend_backup_charts_20261206`.

Home progress cards now use two desktop columns above 950px and retain a single column on smaller screens. `npm.cmd run build` passed outside the sandbox. Browser visual acceptance remains pending. Backup: `frontend_backup_columns_20261206`.

Home layout: the creation form now always shows channel, per-scene duration, project name and scene count; the adjacent equal-height panel lists channels and keeps creation/configuration links. Financial charts use the existing local LLM ledger state totals, distinguishing settled amounts that may include estimates from reservations and uncertain outcomes. The scene progress panel spans the full home grid and keeps two desktop columns. `npm.cmd run test` passed 15 tests and `npm.cmd run build` passed outside the sandbox; `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -p test_*.py -q` passed 36 tests. Browser visual acceptance remains pending. No production, inference or paid requests were submitted. Backup: `frontend_backup_home_layout_20261206`.

Home analytics: progress precedes finance, project/job states have explicit badges, and bar charts show settled LLM amounts by project and UTC call day plus scene completions observed as state transitions within a job. First snapshots are excluded and the UI notes that scene history is incomplete; no date is inferred from file timestamps. Pending and uncertain reservations remain in the state breakdown and are excluded from settled spending charts. Unrecognized ledger paths are aggregated without exposing paths. Read-only inspection of the current ledger returned 16 project groups, five call days and two observed scene days. `npm.cmd run test` passed 15 tests and `npm.cmd run build` passed outside the sandbox. Backend discovery passed 37 tests after fixing an initial test failure caused by SQLite connections not closing on Windows. Existing backend requires restart to load `/api/usage/analytics`; no service was interrupted, and browser visual acceptance remains pending. No generation or paid requests were made. Backup: `frontend_backup_analytics_20261206`.

Home financial and scene analytics now use vertical bar charts with a zero baseline, value axis, visible category and value labels, and horizontal scrolling. D3 scales bar heights from the existing data without changing accounting semantics. `npm.cmd run test` passed 15 tests including proportional bar heights; `npm.cmd run build` passed outside the sandbox. Browser visual acceptance remains pending. Backup: `frontend_backup_bar_chart_20261206`.

Chart styling: narrowed the vertical bars and styled the horizontal scrollbar in the pearl-green palette, with a visible keyboard focus indicator. `npm.cmd run build` passed outside the sandbox. Browser visual acceptance remains pending. Backup: `frontend_backup_chart_scroll_20261207`.

Chart labels: reduced bar spacing, limited labels to two lines, and added native hover titles with channel, project identifier and full available video name. Project metadata supplies the name, falling back to the identifier when unavailable. `npm.cmd run test` passed 15 tests; `npm.cmd run build` passed outside the sandbox. Browser visual acceptance remains pending. Backup: `frontend_backup_chart_labels_20261207`.

Chart Y axes now show at most two decimal places with Colombian formatting; currency axes identify USD, cents or micro-USD to preserve readability for small amounts. Exact per-bar USD values remain available. `npm.cmd run test` passed 16 tests and `npm.cmd run build` passed outside the sandbox. Browser visual acceptance remains pending. Backup: `frontend_backup_axis_20261207`.

Chart axis unit now occupies its own line inside the chart container, avoiding overflow beyond the card. `npm.cmd run build` passed outside the sandbox. Browser visual acceptance remains pending. Backup: `frontend_backup_axis_unit_20261207`.
# Publishing implementation history — 2026-12-07

- Added default-on global pause, per-channel pause, exact attempt approval records and an internal YouTube guard with account, scope, audience and media checks; Timo retains a child-directed requirement. Fake-adapter guard tests passed, backend discovery passed 84 before the final state/identity test, and focused policy/channel tests passed 32 afterward. Angular tests passed 18 and build passed. No user-facing approval or upload execution is wired; real-provider and end-to-end validation remain outstanding.

- Added durable YouTube attempt primitives, encrypted session storage, transition history, guarded internal execution and startup recovery to unknown state. Backend discovery passed 79 tests before the final hashtag consistency check; the focused 7-test suite passed afterward. Fake adapters only; the production policy guard, user-facing upload action, publication-status persistence and scheduler remain outstanding.

- Added an official YouTube resumable protocol adapter and optional explicit upload scope. Identity, status and ambiguous-response behavior passed simulated tests; backend discovery passed 72 tests, Angular tests passed 18 and build passed. Adapter orchestration, durable encrypted session state, policy gates, actual upload and official account acceptance remain outstanding.

- Added an event-driven, bounded local-only metadata agent with schema checks, fallback, caching and concurrent-edit protection; it never selects destinations or calls OpenRouter. Backend discovery passed 67 tests with mocked model output; Angular tests passed 18 and build passed. Real inference, contextual scheduling and optional budgeted remote fallback remain outstanding.

- Added on-demand SHA-256/ffprobe/FFmpeg media reports, partial YouTube and TikTok checks and explicit unknown Facebook/policy results. Existing Colombia and Timo artifacts passed the offline delivery inspection without modification. Backend discovery passed 63 tests; Angular tests passed 18 and build passed. Real platform validation, derivatives when needed and upload-time revalidation remain outstanding.

- Added persisted, revision-checked editable preparation metadata, a cold-start recommendation that is explicitly not scheduled, checksum-verified video preview, and an Angular Publicaciones list/detail screen backed by actual records. Backend discovery passed 60 tests; Angular tests passed 18 and build passed. Browser host and native pipe remain unavailable. LLM generation, platform validation, calendar and publication execution remain outstanding.

- Per-channel preparation settings now have an editor section and independently select a connected YouTube identity by name and ID; server-side checks reject disconnected or unsupported destinations and automatic publication until an upload adapter exists. Backend discovery passed 59 tests; Angular tests passed 17 and build passed. Final upload-time verification, other platforms and automatic publication remain outstanding.

- YouTube read-only desktop OAuth: encrypted credentials and refresh tokens, PKCE/state, temporary loopback callback, channel discovery, refresh validation and local disconnect, with settings UI. Backend discovery passed 57 tests including a local callback with simulated Google responses; Angular tests passed 16 and build passed. Real credentials, upload scope, publishing adapter and channel assignment remain outstanding.

- Preparation notifications: persisted and deduplicated in the publication transaction; optional confirmed-recipient Telegram dispatch records ambiguous sends without replay and cancels pending deliveries on revocation. Backend discovery passed 53 tests with mocked Telegram outside the sandbox; Angular tests passed 16 and build passed. Other lifecycle notifications and real Telegram acceptance remain outstanding.

- Telegram setup: user-scoped Windows DPAPI, `getMe` verification, one-time private-chat discovery and explicit confirmation, fixed test message, disconnect, and Spanish settings UI. Backend discovery passed 49 tests outside the sandbox; Angular tests passed 16 and build passed outside the sandbox. Telegram network calls were mocked; no real bot was connected. Browser access host and native pipe were unavailable. Automatic notifications remain unimplemented.

- New delivery handoff: exact new-video artifact captured, manifest and SHA-256 checked, ffprobe and FFmpeg validated, completion and outbox committed atomically; a separate consumer creates idempotent authorization/manual-action records without network operations. Existing Colombia and Timo deliveries passed `python -m backend.tests.offline_publishing_delivery` in isolated databases; no historical production is scanned. Backend discovery passed 45 tests. See `specs/publishing.md` for limitations and remaining acceptance.

- Implemented: independent revision-checked channel settings in SQLite and a deterministic, cold-start scheduling preview API. These operations do not publish or connect accounts. Default settings are disabled.
- Verification: `.venv-lora/Scripts/python.exe -m unittest backend.tests.test_publishing -q` passed 3 tests; backend discovery passed 40 before the final immediate-window adjustment; production discovery passed 144 using `llm_config.local.example.json`. Frontend `npm.cmd run test` passed 16 and `npm.cmd run build` passed outside the sandbox.
- Outstanding: production completion outbox and export verification, account and credential management, official provider integrations, publication state machine and scheduler, policy enforcement, notifications, UI, setup guide and live acceptance. No platform integration has been validated.
# Facebook automatic publishing increment (2026-12-08)

- TikTok derivative subset: automatically make a distinct verified CPU-encoded MP4 only for supported codec/frame-rate/dimension failures, while preserving the source; refuse ambiguous, long, oversized or unsupported cases. A synthetic test used real FFmpeg and verifies both hashes and download integrity. Targeted tests passed 25; full backend passed 208 before the final duration safeguard; Angular passed 29 and its production build. No actual delivery was converted during acceptance; human review remains required.

- Durable publication-state events and localhost WebSocket replay now update Angular without discarding unsaved edits. Origin rejection, replay and response ordering are tested. Full backend discovery passed 196; Angular passed 29 tests and the production build. Browser visual acceptance remains pending.

- Live runtime check: separate FastAPI on 18765 and Angular on 14200 served HTTP. `backend.tests.live_channels` and `backend.tests.live_publishing_settings` passed against an isolated database, including after restart. Existing services on 8765/4200 were preserved. No visual browser or isolated frontend-to-backend interaction was possible; browser host and native pipe unavailable.

- Optional OpenRouter metadata fallback is default-off, explicitly consented per channel/revision, capped by the existing ledger and channel production budget, and limited to a specifically configured task/model. One durable claim and zero generation retries prevent automatic replay. A simulated timeout with the real isolated ledger retained an uncertain reservation. Agent tests passed 9; full backend discovery passed 194 before the final guard test; production tests passed 144, Angular tests passed 28 and build passed. Real paid/provider acceptance remains outstanding.

- Native YouTube approval now shares account-scoped history conflict checks with local/automatic scheduling. Targeted native/scheduler/automatic tests passed 26; full backend discovery passed 191 outside the sandbox. The publishing agent's optional budgeted OpenRouter fallback remains open.

- Editorial configuration: channel language, audience country codes and per-platform guidance are revisioned and frozen into new preparations; the local agent receives only the applicable untrusted editorial context. Full backend discovery passed 190 tests; targeted publishing/agent tests passed 15, Angular tests 28 and production build passed. Colombia and Timo offline delivery checks passed without changing source media. Country validation is syntactic and generated claims still require review.

- Channel schedule editor: Spanish weekday selection uses the existing revisioned channel settings and requires at least one day; any change clears automatic-publication consent. `backend.tests.test_publishing -q` passed 10 tests, including independent weekday schedules; `npm.cmd run test` passed 28 tests and `npm.cmd run build` passed outside the sandbox. Browser visual acceptance remains pending.

- YouTube metric observations: optional per-account explicit consent, official status-call statistics, timestamped raw values and 29-day local cleanup, with deletion on opt-out/disconnection. No derived scores or statistics-based schedule yet. Full backend discovery passed 188 tests; Angular passed 28 tests and its production build. No real API access; timely deletion depends on the service being online. See `specs/publishing.md` for Google policy and storage limitations.

- TikTok manual preparation: durable automatic read-only inspection for new deliveries, bounded restart recovery, deduplicated review notifications and status in the detail UI. `backend.tests.test_manual_media` and `backend.tests.test_manual_reminders` passed 18 tests; full backend discovery passed 187; Angular tests passed 27 and build passed. Offline delivery checks ran the real worker against the existing Colombia and Timo exports without modifying them. No platform acceptance is implied; derivatives and official TikTok authorization remain outstanding.

- Scheduling history: include one confirmed publication per attempt and account in YouTube planning, manual scheduling and missed-time recalculation; prefer Facebook's actual confirmed time over the requested time. When the actual time is absent, use the confirmation observation as a conservative boundary. The four affected backend test modules passed 44 tests; full backend discovery passed 174 tests outside the sandbox. No live platform calls were made.

- Cancellation/consent follow-up: worker rechecks the persisted queue after acquiring the write lock; a regression test cancels between selection and execution and verifies no upload. Changing any visible publishing setting clears automatic consent. `.venv-lora\Scripts\python.exe -m unittest backend.tests.test_facebook_automatic -q`: 15 passed; `npm.cmd run test`: 27 passed outside the sandbox. Browser inspection remains blocked by the unavailable Computer Use native pipe.

- Implemented per-revision explicit Page authorization, durable new-delivery queue, native or local scheduling, pause, revocation checks and safe unknown-outcome handling. The account is fixed by channel configuration and revalidated before writes. No historical deliveries are enqueued. Local scheduling requires a running service; remote schedules are not cancelled by a local pause.
- Offline evidence: `.venv-lora\Scripts\python.exe -m unittest backend.tests.test_facebook_automatic -q` passed 14 tests including inherited Reel tests. `.venv-lora\Scripts\python.exe -m unittest discover -s backend/tests -p test_*.py -q` passed 167 tests; `npm.cmd run test` passed 27 tests and `npm.cmd run build` passed. DPAPI and Angular commands required execution outside the sandbox after access-denied errors. Meta credentials, app review and real Page acceptance remain outstanding; no live publication was attempted.

- [x] Notify successful video production independently of publication configuration. The completion transaction records one in-app event and queues an optional verified-recipient Telegram message; focused tests passed 6 and full backend discovery passed 233 outside the sandbox. Live Telegram delivery remains part of manual acceptance.

# Facebook direct Page token increment (2026-12-09)

- [x] Added a second Facebook connection method, `Conectar mediante token de página`, that validates a direct Page Access Token through `GET /me?fields=id,name` and `/debug_token` without a redirect URI, public callback or public backend.
- [x] Validation requires `type=PAGE`, a matching `profile_id`, the supplied or reused Meta app identity, the three publishing scopes, granular Page targeting when returned, a valid token expiration and data-access expiration, and publishing capability. User tokens, wrong Pages, expired tokens, restricted permissions and unknown/zero expirations fail closed; unknown expiration is never treated as permanent.
- [x] Direct tokens and app secrets use the existing Windows DPAPI vault. API responses, logs, notifications, WebSocket events and frontend state never contain a complete token or secret. Replacement is bound to the selected Page ID and disconnection clears the local credential.
- [x] Direct-token Pages reuse the existing dynamic channel registry, publication scheduler, Facebook Reels adapter, duplicate-prevention and recovery paths. A Page is assignable only while connected, encrypted-token present and publishing-ready; OAuth mapping behavior is unchanged.
- [x] Added a bounded background connection monitor that distinguishes invalid/expired tokens, expiring data access, revoked or restricted permissions, unavailable publishing and temporary Meta API errors, with deduplicated in-app/Telegram alerts. No automatic token refresh is attempted.
- [x] Extended the Angular Facebook screen with the two methods, secure token input, detected Page identity, status, permissions, expirations, publishing availability, validation errors, replace-token and disconnect actions, plus concise Spanish Graph API Explorer instructions.
- [x] Automated tests use mocked Graph API responses only: direct connection without redirect, multiple independent Pages, replacement binding, user/expired/data-expired/restricted token rejection, OAuth migration, automatic publishing, monitor outcomes and permalink validation.
- Evidence: focused Facebook suites passed 39 tests in the final rerun, including replacement binding. Full backend discovery `.venv-lora/Scripts/python.exe -m unittest discover -s backend/tests -q` passed 242 tests outside the sandbox. `npm.cmd run test` passed 33 tests and `npm.cmd run build` passed outside the sandbox.
- Limitations: no real Meta token, app-review flow, upload or publication was used. Token validation does not guarantee public Reel eligibility; Meta app review/access level, Page task permissions and Reels API constraints still apply. Public URLs are shown only when Meta returns an approved permalink. Backups: `backend_backup_facebook_direct_token_20261209` and `frontend_backup_facebook_direct_token_20261209`.
- Official requirements rechecked on 2026-12-09 against the Meta Reels publishing guide (HTTP 200): `video_reels` start/upload/finish, host-validated `rupload`, Unix `scheduled_publish_time`, `DRAFT`/`SCHEDULED`/`PUBLISHED`, boolean `is_ai_generated`, required Page permissions, 10-minute to 29-day scheduling, and 30 published Reels per Page in a moving 24-hour period.

# Narration continuity adjustment — 2026-12-09

- [x] Update Colombia and generic channel creative prompts so the narration is one continuous documentary script split across scenes, not one sentence per scene; multiple sentences per scene are allowed, the opening is a topic-specific hook, the voice flows across scene cuts, and the final scene includes a call to action to comment or follow the channel.
- [x] Target about 2.7 words per second across the total video duration and concatenate cached scene narration continuously with a short gap instead of waiting for each scene start; existing saved plans and scripts are not rewritten on recovery.
- Evidence: `.venv-lora\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -q` passed 144 tests; `py_compile` passed for `colombia_creative.py`, `audio_production.py` and the two modified tests. No provider call, paid request, media generation or source-media change was made. Pre-change backups are in `backend_backup_narration_style_20261209`.
- [ ] Human listening and audiovisual review of newly generated scripts remains required.

# MiniMax audio muting — 2026-12-09

- [x] Force the original MiniMax clip audio to zero in narrated topic deliveries and feed silence into scene concatenation; narration, ambience and effects remain the only audio layers.
- [x] Default Colombia to no original audio, automatic scene-based ambience and sound effects; normalize legacy channel views and remove the original-audio controls from the channel editor.
- Evidence: full local-only `tests` discovery passed 146 tests; full backend discovery passed 248 tests outside the sandbox; Angular tests passed 34 and the production build passed outside the sandbox. No provider call, paid request, video generation or source-media change was made. Backups: `backend_backup_mute_minimax_audio_20261209` and `frontend_backup_mute_minimax_audio_20261209`.
- [ ] Human listening and synchronization review of the new ambience/effects mix remains required.

# Narration timing recovery - 2026-12-09

- [x] Allow continuous Colombia narration to span scene cuts when the total spoken time plus fixed gaps fits the video within the 1.35x speed cap.
- [x] Reserve gap time before computing the global speed factor so the last narration ends inside the delivery instead of being trimmed.
- [x] Accept cross-scene narration timing in subtitle generation while validating the recorded end against the delivery duration.
- [x] Return an actionable Spanish error for narration timing failures instead of the generic production message.
- Evidence: `.venv-lora\Scripts\python.exe -m unittest tests.test_audio_production tests.test_postproduction backend.tests.test_backend -q` passed 22 tests; full local discovery `-m unittest discover -s tests -p "test_*.py" -q` passed 148 tests; `py_compile` passed for the modified modules and tests. Recovered the affected project with audio, subtitles and watermark; ffprobe and volumedetect verified the delivery; a frame at 2 s shows the burned subtitles and watermark. Human audiovisual review remains required. Pre-change backup: `backend_backup_narration_timing_20261209`.

# Production and Studio timing UI - 2026-12-09

- [x] Redesign Producción with active/completed counters, richer job cards, work summary, generation-time bars per scene and a clearer event timeline.
- [x] Redesign Estudio with project meta chips, per-scene timing badges, a generation-time strip, preview metadata and a project summary card.
- [x] Persist `completed_at` and `generation_seconds` for new Colombia scenes; keep Timo `duration_minutes` and derive marked estimates for older projects.
- Evidence: `npm.cmd run build` passed outside the sandbox; focused frontend tests passed 3 tests; backend timing and historical pipeline tests passed 12 tests; `py_compile` passed. Full frontend run passed 32 tests with 2 pre-existing unrelated `publications.spec.ts` provider failures. Full local suite was blocked by an active GPU lock from another recovery job. Browser visual acceptance remains pending.

# Petrol teal theme - 2026-12-09

- [x] Update the existing root theme tokens to the dark petrol teal/electric cyan palette and recolor global styles without changing layout, spacing, typography, icons, routes or behavior.
- [x] Recolor inline component styles, SVG wave stops, progress fills, focus outlines and existing glow effects; keep warning/error semantics and add semantic success tokens.
- [x] Preserve responsive rules and interactive states; introduce no dependencies or new decorative elements.
- Evidence: `postcss.parse()` validated `frontend/src/styles.css` (`CSS parse OK`, 33,672 bytes); TypeScript `transpileModule` syntax checks found no diagnostics in the recolored files. The remaining 21 diagnostics are pre-existing invalid em-dash characters in `info.ts`, `production.ts` and `studio.ts`, which were not touched. `npm.cmd run build` remains blocked by the sandbox read denial for `C:\Users\smate` and those pre-existing errors, so build/test success is not claimed. Pre-change backup: `frontend_backup_theme_20261209`.
- [ ] Browser visual acceptance and full build/test validation remain pending until the sandbox read denial and pre-existing TypeScript/template errors are resolved.
- Validation: `ng test --watch=false` also failed before executing tests due to the sandbox read denial and the pre-existing errors.
- [x] Add futuristic motion: ambient drift, navigation/online pulses, card and media hover elevation, input focus glow, button sheen, wave, progress and chart animations; keep motion disabled for reduced-motion users.
- Evidence: `postcss.parse()` on `frontend/src/styles.css` passed after the motion pass. No additional build or unit-test runs were performed per user request.

# Colombia visual authenticity prompts - 2026-12-09

- [x] Add `colombia_prompt_config.json` with editable guidance for region, people and faces, wardrobe and textiles, architecture and objects, daily life and ambience, symbols and continuity.
- [x] Apply the guidance to both the Colombia creative plan and cinematic prompt stages, while preserving topic, period, research uncertainty and existing channel overrides.
- [x] Require flags, coats of arms, logos, maps, lettering and the word Colombia only when the specific scene explicitly needs them.
- [x] Add editable regional guides for Andean, Caribbean, Pacific, Eastern plains, Amazon and insular settings, selected from the topic and plan context.
- [x] Audit newly generated Colombia prompts for concrete detail, place, period, materials and conditional clothing before saving or submission; a failed audit blocks generation and records `creative/prompt_audit.json` on success.
- Evidence: `.venv-lora\Scripts\python.exe -m unittest tests.test_colombia_creative tests.test_dynamic_topic_pipeline.DynamicTopicPipelineTests.test_colombia_planner_preserves_specialized_prompt_and_uses_model_snapshot -q` passed 4 tests. No provider call, paid request, media generation or source-media change was made. Pre-change backup: `backend_backup_colombia_style_20261209`.
- [ ] Generated-video regional accuracy and audiovisual quality still require human review; the structural audit does not prove historical truth.

# Futuristic motion refinements - 2026-12-09

- [x] Make the scene-progress donut more visibly animated with a pulsing arc glow, breathing halo and brighter cyan sweep.
- [x] Animate `Interrumpido`/error production chips only when the production is one of the two most recent across active jobs and recent projects; keep semantic amber warning colors.
- [x] Add a constant, low-contrast petrol-teal background field (drifting grid and aurora) behind all screens, disabled under reduced motion.
- Evidence: `postcss.parse()` passed (`CSS parse OK`) and `git diff --check` was clean. No build or unit-test run was performed for this visual pass per user request. Pre-change backup: `frontend_backup_motion_20261209`.

# Motion visibility fixes - 2026-12-09

- [x] Restrict donut reveal, glow, halo and sweep animations to productions below 100% scene completion.
- [x] Move the animated background field onto `.app-shell` itself and increase its subtle contrast so the petrol grid and auroras are visible on every screen.
- [x] Apply the interrupted/error chip pulse to the two newest active jobs and the two newest recent projects, strengthening the amber background, border and glow animation.
- [x] Animate `running`/`generating` scene chips with a flowing cyan fill sized by the production scene percentage.
- Evidence: `postcss.parse()` passed (`CSS parse OK`) and TypeScript syntax validation of `home.ts` passed. No build or unit-test run was performed per user request. Pre-change backup: `frontend_backup_motion2_20261209`.

# Home copy and scene-progress cleanup - 2026-12-09

- [x] Remove `Crea videos incre?bles con Inteligencia Artificial`, `De la idea al video final, en un solo lugar.` and `Completa los datos para comenzar.` from the home screen.
- [x] Keep `Crea tu video` as the create-panel heading and increase it to 30px.
- [x] Change the active scene chip to the completed-scene semantic colors with a solid progress fill, removing the animated gradient.
- Evidence: `postcss.parse()` passed (`CSS parse OK`) and TypeScript syntax validation of `home.ts` passed. No build or unit-test run was performed per user request. Pre-change backup: `frontend_backup_motion3_20261209`.

# Motion pass: queue donut, scene border and Production page - 2026-12-09

- [x] Increase background motion speed and keep the animated aurora behind page content.
- [x] Add a pulsing success border to the active scene chip in home while preserving the solid progress fill.
- [x] Show a 0% waiting donut with a rotating dashed ring and `en espera` copy for queued jobs in home.
- [x] Add Production page animations: staggered job rows, active-job glow, state pulses, event pings, generation-row hover and incident-panel glow.
- Evidence: `postcss.parse()` passed (`CSS parse OK`) and TypeScript syntax validation passed for `home.ts` and `production.ts`. No browser screenshots, browser tests, build or unit-test run was performed per user request. Pre-change backup: `frontend_backup_motion5_20261209`.

# Background tone and queue-donut cleanup - 2026-12-09

- [x] Increase background animation speed to 9s/8s.
- [x] Darken the background aurora, grid and glow opacity.
- [x] Remove the dashed circle and its animation from the queued-job donut.
- Evidence: `postcss.parse()` passed (`CSS parse OK`) and TypeScript syntax validation passed for `home.ts` and `production.ts`. No browser screenshots, browser tests, build or unit-test run was performed per user request. Pre-change backup: `frontend_backup_motion6_20261209`.

# Desktop launcher - 2026-12-12

- [x] Add a native desktop launcher that finds the project root and reuses or starts the local backend and Angular interface.
- [x] Wait for both HTTP endpoints before opening the browser, then reuse or start ComfyUI and wait until its system stats report devices.
- [x] Open the interface with an explicit pending warning if ComfyUI cannot start, with Spanish progress and failure messages.
- [x] Keep services active when the launcher closes, with an explicit stop action that also terminates the actual port listeners.
- [x] Keep runtime wrappers and logs outside the repository under `%TEMP%\FabricaVideos`.
- Evidence: build script compiled `Fabrica de Videos.exe`; `--check` exited `0`; the real `--smoke` test outside the sandbox exited `0` and left owned backend/Angular listeners closed. A real UI smoke with `--no-browser` opened window `Fábrica de Videos`, reached both endpoints, and closed the launcher window. The updated smoke reused running services and ComfyUI (`reused=True`, `comfy=ready`) without stopping ComfyUI. A cold ComfyUI start was not exercised because an active production was running. The sandboxed Angular build failure was environmental. No inference, paid request, model download or source-media change was made.
