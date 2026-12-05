from pydantic import BaseModel, Field

class ProductionRequest(BaseModel):
    channel: str = Field(pattern=r'^(timo|colombia_antano)$')
    project: str = Field(pattern=r'^[a-zA-Z0-9_-]+$')

class PostproductionRequest(ProductionRequest):
    source: str
    use_channel_branding: bool = False
