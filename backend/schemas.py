from typing import Annotated, Any, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

class ChannelDraft(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default='', max_length=2000)
    theme: str = Field(default='', max_length=120)
    audience: str = Field(default='', max_length=500)
    language: str = Field(default='es', pattern=r'^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$')
    cover: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}\.(?:png|jpg|webp)$')
    reference_image: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}\.(?:png|jpg|webp)$')
    input_type: Literal['topic', 'story'] = 'topic'
    research_strategy: Literal['none', 'colombia_historical'] = 'none'
    strategy: Literal['direct_t2v', 'reference_i2v'] = 'direct_t2v'
    generation_format: Literal['vertical', 'square', 'horizontal'] = 'vertical'
    i2v_lora: Literal['turbo', 'none'] = 'turbo'
    objectives: str = Field(default='', max_length=4000)
    categories: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(default_factory=list, max_length=30)
    narrative_tone: str = Field(default='', max_length=500)
    storytelling_style: str = Field(default='', max_length=1000)
    editorial_instructions: str = Field(default='', max_length=12000)
    visual_instructions: str = Field(default='', max_length=12000)
    negative_instructions: str = Field(default='', max_length=4000)
    required_elements: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(default_factory=list, max_length=30)
    prohibited_elements: list[Annotated[str, Field(min_length=1, max_length=500)]] = Field(default_factory=list, max_length=30)
    character_description: str = Field(default='', max_length=4000)
    character_consistency: str = Field(default='', max_length=4000)
    default_scene_count: int = Field(default=3, ge=1, le=20)
    default_scene_duration: int = Field(default=5, ge=1, le=60)
    audio_voice: str = Field(default='es-MX-JorgeNeural', pattern=r'^[A-Za-z0-9-]{1,80}$')
    narration_language: str | None = Field(default=None, pattern=r'^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$')
    narration_enabled: bool = True
    narration_volume: float = Field(default=1.0, ge=0, le=2, allow_inf_nan=False)
    original_audio_enabled: bool = False
    audio_ambient_volume: float = Field(default=0.0, ge=0, le=1, allow_inf_nan=False)
    audio_ducking: bool = True
    audio_loudness_lufs: float = Field(default=-16, ge=-30, le=-10, allow_inf_nan=False)
    ambience_category: Literal['none', 'auto', 'forest', 'rain', 'river', 'mountain_wind', 'custom'] = 'auto'
    ambience_asset: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}\.(?:wav|mp3|flac)$')
    ambience_volume: float = Field(default=0.45, ge=0, le=2, allow_inf_nan=False)
    sound_effects: bool = True
    effects_volume: float = Field(default=0.7, ge=0, le=2, allow_inf_nan=False)
    effect_assets: dict[Literal['footsteps_grass', 'footsteps_soil', 'footsteps_rocks', 'footsteps_wood', 'jump', 'landing', 'splash', 'object', 'leaves'], Annotated[str, Field(pattern=r'^[a-f0-9]{64}\.(?:wav|mp3|flac)$')]] = Field(default_factory=dict, max_length=9)
    timo_ambience_enabled: bool = True
    timo_effects_enabled: bool = True
    timo_ambience_volume: float = Field(default=0.45, ge=0, le=2, allow_inf_nan=False)
    timo_effects_volume: float = Field(default=0.7, ge=0, le=2, allow_inf_nan=False)
    subtitles: bool = True
    subtitle_mode: Literal['burn', 'selectable'] = 'burn'
    subtitle_font_size: int = Field(default=10, ge=5, le=40)
    subtitle_color: str = Field(default='#FFFFFF', pattern=r'^#[0-9A-Fa-f]{6}$')
    subtitle_outline_color: str = Field(default='#000000', pattern=r'^#[0-9A-Fa-f]{6}$')
    subtitle_position: Literal['bottom', 'top'] = 'bottom'
    subtitle_words_per_phrase: int = Field(default=4, ge=1, le=20)
    watermark: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}\.(?:png|jpg|webp)$')
    watermark_enabled: bool = False
    watermark_position: Literal['top_right', 'top_left', 'bottom_right', 'bottom_left'] = 'top_right'
    watermark_width: int = Field(default=290, ge=10, le=1000)
    thumbnail: bool = True
    export_profile: Literal['source', 'vertical_720', 'square_720', 'horizontal_720'] = 'source'
    max_production_budget: float | None = Field(default=None, ge=0, le=1000, allow_inf_nan=False)
    llm_provider: Literal['ollama', 'openrouter'] | None = None
    llm_model: str | None = Field(default=None, min_length=1, max_length=200, pattern=r'^[A-Za-z0-9._:/-]+$')
    llm_reasoning: Literal['minimal', 'low', 'medium', 'high', 'xhigh'] | None = None
    llm_max_tokens: int | None = Field(default=None, ge=128, le=16384)

    @model_validator(mode='after')
    def check_subtitle_source(self):
        if not self.narration_enabled and self.subtitles:
            raise ValueError('Narration subtitles require narration')
        if self.narration_enabled and self.narration_language and not self.audio_voice.lower().startswith(self.narration_language.lower() + '-'):
            raise ValueError('Narration voice must match the selected narration language')
        if bool(self.llm_provider) != bool(self.llm_model):
            raise ValueError('Provider and model must be selected together')
        if self.llm_reasoning and self.llm_provider != 'openrouter':
            raise ValueError('Reasoning effort requires an OpenRouter model')
        if self.ambience_category == 'custom' and not self.ambience_asset:
            raise ValueError('Custom ambience requires a sound asset')
        return self

class ChannelCreate(ChannelDraft):
    id: str = Field(pattern=r'^[a-z0-9]+(?:_[a-z0-9]+)*$', max_length=64)

class ChannelUpdate(ChannelDraft):
    revision: int = Field(ge=1)

class ChannelRevision(BaseModel):
    revision: int = Field(ge=1)

class ChannelDuplicate(BaseModel):
    id: str = Field(pattern=r'^[a-z0-9]+(?:_[a-z0-9]+)*$', max_length=64)
    name: str = Field(min_length=1, max_length=120)

class ChannelView(ChannelDraft):
    publication_audience_required: Literal['made_for_kids'] | None = None
    id: str
    revision: int
    schema_version: int
    created_at: str
    modified_at: str
    archived: bool
    production_available: bool
    postproduction: dict[str, Any] | None = None

class ChannelRevisionView(BaseModel):
    id: str
    revision: int
    schema_version: int
    created_at: str
    configuration: dict[str, Any]

class ChannelTemplateView(BaseModel):
    id: str
    name: str
    settings: ChannelDraft

class ChannelAssetPage(BaseModel):
    items: list[str]
    next_cursor: str | None = None

class DurationCapability(BaseModel):
    min: int
    max: int

class GenerationFormatCapability(BaseModel):
    id: Literal['vertical', 'square', 'horizontal']
    name: str
    aspect_ratio: str
    megapixels: float

class StrategyCapability(BaseModel):
    id: str
    name: str
    available_for_new_channels: bool
    input_types: list[Literal['topic', 'story']]
    workflows: list[str]
    models: list[str]
    duration_seconds: DurationCapability
    requires_reference_image: bool
    resolution: str
    aspect_ratio: str
    lora_options: list[str] = Field(default_factory=list)
    generation_formats: list[GenerationFormatCapability]

class ChannelModelOption(BaseModel):
    provider: Literal['ollama','openrouter']
    model: str
    reasoning_levels: list[str]

class ChannelModelsView(BaseModel):
    models: list[ChannelModelOption]

class ProductionRequest(BaseModel):
    channel: str = Field(pattern=r'^[a-z0-9]+(?:_[a-z0-9]+)*$', max_length=64)
    project: str = Field(pattern=r'^[a-zA-Z0-9_-]+$')

class PostproductionRequest(ProductionRequest):
    source: str
    use_channel_branding: bool = False

class NewProductionRequest(ProductionRequest):
    project: str = Field(pattern=r'^[a-z0-9]+(?:_[a-z0-9]+)*$', max_length=80)
    text: str = Field(min_length=1, max_length=12000)
    scenes: int = Field(ge=1, le=20)
    duration: int = Field(ge=1, le=60)


class ProjectVersionRequest(ProductionRequest):
    model_config = ConfigDict(extra='forbid', strict=True)
    mode: Literal['full', 'scenes']
    scenes: list[int] = Field(default_factory=list, max_length=100)

    @model_validator(mode='after')
    def check_version_selection(self):
        if len(self.scenes) != len(set(self.scenes)):
            raise ValueError('Scene selection must not contain duplicates')
        if self.mode == 'scenes' and not self.scenes:
            raise ValueError('Select at least one scene to regenerate')
        if self.mode == 'full' and self.scenes:
            raise ValueError('Full versions must not include a scene selection')
        if any(not 1 <= scene <= 1000 for scene in self.scenes):
            raise ValueError('Scene identifiers must be positive')
        return self
