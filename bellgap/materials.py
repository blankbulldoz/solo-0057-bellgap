from .capture import parse_capture
from .policy import parse_policy
from .roster import parse_roster
from .schema import InputError


PARSERS = {'policy': parse_policy, 'capture': parse_capture, 'roster': parse_roster}


def normalize(kind, raw):
    if not isinstance(kind, str) or kind not in PARSERS:
        raise InputError('预检和登记只接受策略或录制')
    return PARSERS[kind](raw)


def resolve(vault, kind, source):
    raw = vault.read(kind, source) if isinstance(source, str) else source
    return normalize(kind, raw)
