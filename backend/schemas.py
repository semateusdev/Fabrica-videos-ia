from pydantic import BaseModel, Field

class ProductionRequest(BaseModel):
    channel: str = Field(pattern=r'^(timo|colombia_antano)$')
    project: str = Field(pattern=r'^[a-zA-Z0-9_-]+$')

class PostproductionRequest(ProductionRequest):
    source: str
    use_channel_branding: bool = False

class NewProductionRequest(ProductionRequest):
    project: str = Field(pattern=r'^[a-z0-9]+(?:_[a-z0-9]+)*$', max_length=80)
    text: str = Field(min_length=1, max_length=12000)
    scenes: int = Field(ge=1, le=20)
    duration: int = Field(ge=1, le=60)
