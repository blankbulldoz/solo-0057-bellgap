from .capture import parse_capture
from .policy import parse_policy
from .schema import InputError
from .units import capture_to_seconds, policy_to_seconds


PARSERS = {'policy': parse_policy, 'capture': parse_capture}
CONVERTERS = {'policy': policy_to_seconds, 'capture': capture_to_seconds}


def normalize(kind, raw):
    if not isinstance(kind, str) or kind not in PARSERS:
        raise InputError('预检和登记只接受策略或录制')
    return PARSERS[kind](raw)


def resolve(vault, kind, source, convert=False):
    raw = vault.read(kind, source) if isinstance(source, str) else source
    document = normalize(kind, raw)
    return CONVERTERS[kind](document) if convert else document
