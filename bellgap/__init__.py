"""告警策略与计时的可复算演练服务。"""

# 现行封存规约：时刻与时长以整数秒表达。bellgap/1 的分钟档案由
# ``bellgap.legacy`` 按其签发时的规约继续复算。
ENGINE_VERSION = 'bellgap/2'
LEGACY_VERSION = 'bellgap/1'
