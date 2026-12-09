# Current migration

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

- [x] Align Angular OAuth payloads with strict FastAPI schemas. Read-only, publishing and remote-management modes send only their selected capability fields; Facebook and TikTok contract tests cover their empty bodies. Live account acceptance remains manual.
