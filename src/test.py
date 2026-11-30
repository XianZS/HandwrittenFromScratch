from context import truncate_tool_result
from scheduler import next_run
from datetime import datetime, timedelta


def test_truncate_tool_result():
    text = "x" * 10000
    out = truncate_tool_result(text)
    print(out)
    print(len(out))


def test_print():
    a = [1, 2, 3]
    print(a, sep=";;;")


# 测试函数：验证 next_run 的各种时间规则
def test_next_run():
    # 用一个固定基准时间做测试，方便断言
    base = datetime(2026, 11, 30, 8, 0, 0)

    # 1) every 30m：应在基准时间上加 30 分钟
    assert next_run("every 30m", base) == base + timedelta(minutes=30)

    # 2) every 2h：应在基准时间上加 2 小时
    assert next_run("every 2h", base) == base + timedelta(hours=2)

    # 3) every 5m：刚好等于最小间隔，应允许
    assert next_run("every 5m", base) == base + timedelta(minutes=5)

    # 4) every 1m：小于最小间隔，应抛出 ValueError
    try:
        next_run("every 1m", base)
        assert False, "every 1m 本应抛出 ValueError"
    except ValueError:
        pass

    # 5) daily 09:00：基准是 08:00，今天 09:00 还没到，返回今天
    assert next_run("daily 09:00", base) == datetime(2026, 11, 30, 9, 0, 0)

    # 6) daily 07:00：基准是 08:00，今天 07:00 已过，返回明天
    assert next_run("daily 07:00", base) == datetime(2026, 12, 1, 7, 0, 0)

    # 7) daily 24:00：小时非法，应抛出 ValueError
    try:
        next_run("daily 24:00", base)
        assert False, "daily 24:00 本应抛出 ValueError"
    except ValueError:
        pass

    # 8) 无法识别的规则，应抛出 ValueError
    try:
        next_run("weekly monday", base)
        assert False, "无法识别的规则本应抛出 ValueError"
    except ValueError:
        pass

    # 全部通过则打印提示
    print("next_run 全部测试通过")


# 直接运行本文件时执行测试
if __name__ == "__main__":
    test_next_run()
