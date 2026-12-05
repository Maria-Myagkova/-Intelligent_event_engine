from typing import Literal
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')
    database_url: str = 'postgresql+psycopg://radar:radar@127.0.0.1:5433/radar'
    llm_provider: Literal['ollama', 'openai_compatible'] = 'ollama'
    llm_base_url: str = 'https://ai.itmai.ru/v1'
    llm_api_key: SecretStr = SecretStr('')
    llm_model: str = 'deepseek-v4.1-flash'
    llm_timeout: int = Field(default=180, ge=5, le=600)
    llm_max_tokens: int = Field(default=3500, ge=256, le=12000)
    llm_response_format: Literal['json_object', 'json_schema', 'prompt'] = 'json_object'
    ollama_base_url: str = 'http://127.0.0.1:11434'
    ollama_model: str = 'qwen3:8b'
    ollama_num_ctx: int = 8192
    ollama_num_batch: int = 64
    ollama_num_gpu: int | None = None
    ollama_use_mmap: bool = True
    ollama_timeout: int = 240
    chunk_chars: int = 4000
    chunk_overlap: int = 400
    worker_lease_seconds: int = 1800
    upload_dir: str = './data/uploads'
    notification_webhook_url: str = ''
    notification_webhook_secret: SecretStr = SecretStr('')
    source_data_dir: str = './data/sources'
    source_registry_max_files: int = Field(default=0, ge=0, le=25000)
    source_eis_region: str = Field(default='67', pattern=r'^[0-9]{2,3}$')
    source_eis_query: str = ''
    source_eis_pages: int = Field(default=8, ge=1, le=50)
    source_eis_lookback_days: int = Field(default=30, ge=1, le=365)
    source_vacancy_region: str = Field(default='6700000000000', pattern=r'^[0-9]{13}$')
    source_vacancy_pages: int = Field(default=20, ge=1, le=100)
    source_ria_article_text: bool = False
    source_ria_article_limit: int = Field(default=8, ge=1, le=50)
    source_corp_msp_article_limit: int = Field(default=12, ge=1, le=30)
    source_company_sites: str = 'https://dragon-fly.su/contacts/'
    source_enabled: str = 'sme_registry,fns_debt,fns_income,eis,trudvsem,ria,corp_msp,rbc,entity_enrichment'

    @model_validator(mode='after')
    def bounds(self):
        if not 0 <= self.chunk_overlap < self.chunk_chars <= 6000:
            raise ValueError('Required: 0 <= overlap < chunk_chars <= 6000')
        timeout = self.llm_timeout if self.llm_provider == 'openai_compatible' else self.ollama_timeout
        if self.worker_lease_seconds < 2 * timeout + 60:
            raise ValueError('Lease must cover two model calls per chunk')
        if self.llm_provider == 'openai_compatible':
            from urllib.parse import urlparse
            target = urlparse(self.llm_base_url)
            if target.scheme != 'https' and target.hostname not in ['127.0.0.1', 'localhost']:
                raise ValueError('Remote model API must use HTTPS')
        if self.notification_webhook_url and not self.notification_webhook_secret.get_secret_value():
            raise ValueError('Webhook delivery requires NOTIFICATION_WEBHOOK_SECRET')
        sources = {s.strip() for s in self.source_enabled.split(',') if s.strip()}
        if sources - {'sme_registry', 'fns_debt', 'fns_income', 'eis', 'trudvsem', 'ria', 'corp_msp', 'rbc', 'entity_enrichment'}:
            raise ValueError('Unknown source in SOURCE_ENABLED')
        return self


settings = Settings()
