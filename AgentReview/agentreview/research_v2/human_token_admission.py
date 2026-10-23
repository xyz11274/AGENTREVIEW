"""Fail-closed admission of externally frozen chat-token calibration receipts."""
from pathlib import Path

from .config import ModelConfig
from .io import file_sha256, read_json, value_sha256
from .token_accounting import count_chat_tokens, tokenizer_identity


def validate_token_admission(ref, model):
    def bound(binding):
        if (not isinstance(binding, dict) or not isinstance(binding.get('path'), str)
                or not isinstance(binding.get('sha256'), str)
                or file_sha256(binding['path']) != binding['sha256']):
            raise ValueError('Token calibration requires externally bound unchanged artifacts')
        return read_json(binding['path'])

    config = model if isinstance(model, ModelConfig) else ModelConfig(**model)
    receipt = bound(ref)
    if (receipt.get('protocol') != 'human-token-accounting-calibration-v1'
            or receipt.get('status') != 'verified'
            or receipt.get('test_only') is not False
            or receipt.get('model_identity') != config.identity()
            or receipt.get('encoder_identity') != tokenizer_identity()):
        raise ValueError('Formal token accounting requires verified model/encoder evidence, not a local estimate default')
    cases = receipt.get('cases')
    purposes = {'empty_memory', 'max_memory', 'long_paper'}
    if not isinstance(cases, list) or len(cases) != 3 or {c.get('purpose') for c in cases} != purposes:
        raise ValueError('Token calibration requires all three frozen non-evaluation probe cases')
    for case in cases:
        request, response = bound(case['request']), bound(case['response'])
        if request.get('data_scope') != 'synthetic_non_evaluation' or request.get('test_only') is not False:
            raise ValueError('Token probes must be recorded non-evaluation requests')
        messages = request.get('messages')
        if not isinstance(messages, list) or not messages:
            raise ValueError('Token calibration requires actual complete request messages')
        local = count_chat_tokens(messages, config)['input_tokens']
        usage = response.get('usage', {})
        if (response.get('test_only') is not False or not isinstance(response.get('id'), str)
                or not response['id'] or response.get('model') != config.response_model
                or type(usage.get('prompt_tokens')) is not int or usage['prompt_tokens'] != local
                or type(request.get('max_tokens')) is not int or request['max_tokens'] <= 0
                or len(response.get('choices', [])) != 1
                or response['choices'][0].get('finish_reason') != 'stop'):
            raise ValueError('API usage does not verify the actual complete-chat token counter')
    return {'protocol': receipt['protocol'], 'receipt_sha256': ref['sha256'],
            'encoder_identity': tokenizer_identity(), 'case_count': len(cases)}
