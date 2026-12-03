"""绝对起点与带时区本地时刻的解析。

录制本身使用从 0 开始的整数分钟；值班演练额外要求一个明确的绝对起点，
把第 tick 分钟对应到真实时点。值班表用 IANA 时区里的本地交接时间表达，
本模块负责把本地时刻解析成可复核的 UTC 时点，并识别回拨产生的本地时刻
歧义（同一本地时刻对应两个真实时点）与跳变产生的不存在时刻。
"""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from .schema import InputError, fields, text


def parse_anchor(raw):
    fields(raw, '绝对起点', ('timezone', 'start'), ('start_utc', 'offset_seconds'))
    zone_name = text(raw['timezone'], '起点时区', 1, 64)
    try:
        zone = ZoneInfo(zone_name)
    except Exception as exc:  # ZoneInfoNotFoundError 是 KeyError 子类
        raise InputError(f'未知时区 {zone_name}') from exc
    start = parse_wall(raw['start'], zone, '起点本地时间')
    parsed = {
        'timezone': zone_name,
        'start': raw['start'],
        'start_utc': format_utc(start.astimezone(timezone.utc)),
        'offset_seconds': offset_seconds(start),
    }
    if 'start_utc' in raw and raw['start_utc'] != parsed['start_utc']:
        raise InputError('绝对起点的 UTC 时点与本地时间不一致')
    if 'offset_seconds' in raw and raw['offset_seconds'] != parsed['offset_seconds']:
        raise InputError('绝对起点的 UTC 偏移与本地时间不一致')
    return parsed


def zone_for(name):
    try:
        return ZoneInfo(name)
    except Exception as exc:
        raise InputError(f'未知时区 {name}') from exc


def parse_wall(value, zone, path):
    """解析 'YYYY-MM-DDTHH:MM:SS' 本地时间，允许结尾可选的 fold 标记。"""
    text(value, path, 10, 27)
    fold = 0
    body = value
    if value.endswith('#fold=0') or value.endswith('#fold=1'):
        fold = int(value[-1])
        body = value[:-8]
    try:
        parsed = datetime.strptime(body, '%Y-%m-%dT%H:%M:%S')
    except ValueError as exc:
        raise InputError(f'{path} 应形如 2026-11-01T01:00:00') from exc
    return parsed.replace(tzinfo=zone, fold=fold)


def offset_seconds(moment):
    return int(moment.utcoffset().total_seconds())


def format_utc(moment):
    return moment.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def format_local(moment):
    return moment.replace(tzinfo=None).strftime('%Y-%m-%dT%H:%M:%S')


def at_tick(anchor, tick):
    """第 tick 分钟（半开区间起点）对应的真实 UTC 时点。"""
    start = datetime.strptime(anchor['start_utc'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    return start + timedelta(minutes=tick)


def local_view(anchor, moment_utc):
    """把 UTC 时点投影回起点时区的本地时间，便于异地值班人对照。"""
    zone = zone_for(anchor['timezone'])
    moment = moment_utc.astimezone(zone)
    return {
        'local': format_local(moment),
        'offset_seconds': offset_seconds(moment),
        'fold': moment.fold,
    }


def classify_wall(moment, zone):
    """判断一个本地时刻在其时区里的真实时点形态。

    返回 unique（唯一）、ambiguous（回拨后出现两次）或 skipped（跳变中不存在）。
    先做一次 UTC 往返：本地时间对不上说明落在时钟前跳的空隙；再比较 fold 0/1
    的偏移，不同即回拨歧义。
    """
    roundtrip = moment.astimezone(timezone.utc).astimezone(zone)
    if roundtrip.replace(tzinfo=None) != moment.replace(tzinfo=None):
        return 'skipped'
    offsets = [offset_seconds(moment.replace(fold=fold).astimezone(zone)) for fold in (0, 1)]
    if offsets[0] != offsets[1]:
        return 'ambiguous'
    return 'unique'
