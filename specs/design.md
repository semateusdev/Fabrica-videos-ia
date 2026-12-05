# Active design

`fabrica.py` routes Colombia to `historical_topic_pipeline.py`; `colombia_creative.py` performs optional research and two structured creative calls via `llm_provider.py` and its persistent ledger. Plans and prompts are checkpointed. The production pipeline builds direct text-only H3 graphs, tracks ComfyUI jobs and preserves completed clips, then uses `historical_assembly.py` and FFmpeg to assemble a disclosed final. Timo keeps its existing route. Model, reasoning and spending limits are configured in `llm_config.colombia.json`.

See `creative-pipeline.md` for usage and safety behavior. Earlier benchmark and financial recovery reports are historical audit records, not active requirements.

`audio_production.py` accepts a small TTS provider interface; the initial implementation is Edge TTS. It measures decoded media metadata with ffprobe, builds per-scene cached speech and places it at the 24 fps assembled scene boundaries. FFmpeg mixes original audio or silence with speech, optionally sidechain-ducks the original, normalizes and limits the output, and copies the disclosed video stream. Hash-addressed output and checkpoints preserve prior deliveries. Timing failures write recovery state; no silent truncation is permitted. The audio-only entry point calls delivery directly and never generates scenes or plans.
