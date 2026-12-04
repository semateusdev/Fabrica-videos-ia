# Active design

`fabrica.py` routes Colombia to `historical_topic_pipeline.py`; `colombia_creative.py` performs optional research and two structured creative calls via `llm_provider.py` and its persistent ledger. Plans and prompts are checkpointed. The production pipeline builds direct text-only H3 graphs, tracks ComfyUI jobs and preserves completed clips, then uses `historical_assembly.py` and FFmpeg to assemble a disclosed final. Timo keeps its existing route. Model, reasoning and spending limits are configured in `llm_config.colombia.json`.

See `creative-pipeline.md` for usage and safety behavior. Earlier benchmark and financial recovery reports are historical audit records, not active requirements.
