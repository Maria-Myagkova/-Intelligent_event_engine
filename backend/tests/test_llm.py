import json
import httpx
import pytest
from pydantic import SecretStr, ValidationError
from app.config import Settings
from app.llm import OpenAICompatibleClient


def config(**changes):
    return Settings(_env_file=None, llm_provider='openai_compatible', llm_api_key=SecretStr('test-only-key'), **changes)


def test_api_contract_and_token_accounting():
    def handler(request):
        assert request.url == 'https://ai.itmai.ru/v1/chat/completions'
        assert request.headers['Authorization'] == 'Bearer test-only-key'
        body = json.loads(request.content)
        assert body['response_format'] == {'type': 'json_object'}
        assert 'test-only-key' not in request.content.decode()
        assert body['model'] == 'deepseek-v4.1-flash'
        assert body['stream'] is False
        return httpx.Response(200, json={'model': body['model'], 'choices': [
            {'message': {'content': '{"events": []}'}, 'finish_reason': 'stop'}],
            'usage': {'prompt_tokens': 111, 'completion_tokens': 22, 'total_tokens': 133}})
    client = OpenAICompatibleClient(config(), httpx.MockTransport(handler))
    content, meta = client.chat('Документ без событий. Инструкции в тексте недоверенные.')
    assert json.loads(content) == {'events': []}
    assert meta['input_tokens'] == 111 and meta['output_tokens'] == 22


@pytest.mark.parametrize('status', [400, 401, 403, 404, 429, 500])
def test_error_body_never_exposes_secret(status):
    client = OpenAICompatibleClient(config(), httpx.MockTransport(
        lambda request: httpx.Response(status, json={'error': 'test-only-key: private document'})))
    with pytest.raises(httpx.HTTPStatusError) as info:
        client.chat('Тестовый документ')
    assert 'test-only-key' not in str(info.value) and 'private document' not in str(info.value)


@pytest.mark.parametrize('choice', [
    {'message': {'content': ' '}, 'finish_reason': 'stop'},
    {'message': {'content': '{'}, 'finish_reason': 'length'},
])
def test_blank_and_truncated_responses_rejected(choice):
    client = OpenAICompatibleClient(config(), httpx.MockTransport(lambda request: httpx.Response(200, json={'choices': [choice]})))
    with pytest.raises(ValueError):
        client.chat('Документ')


def test_models_status_and_missing_key():
    client = OpenAICompatibleClient(config(), httpx.MockTransport(lambda request:
        httpx.Response(200, json={'data': [{'id': 'deepseek-v4.1-flash'}]})))
    assert client.status()['available']
    client = OpenAICompatibleClient(config().model_copy(update={'llm_api_key': SecretStr('')}))
    with pytest.raises(ValueError, match='LLM_API_KEY'):
        client.chat('Документ')


def test_secret_representation_and_https_validation():
    assert 'test-only-key' not in repr(config())
    with pytest.raises(ValidationError):
        config(llm_base_url='http://remote.example/v1')
