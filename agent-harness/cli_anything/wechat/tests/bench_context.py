"""Run with PYTHONPATH=agent-harness. Synthetic group, no desktop or network."""
from datetime import timedelta
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter_ns
from unittest.mock import patch

from cli_anything.wechat.core.group_log import GroupLog
from cli_anything.wechat.core.memory import DailyMemory, local_time
from cli_anything.wechat.core.request import packet


def measure(fn, n):
    values = []
    for i in range(n):
        start = perf_counter_ns()
        result = fn(i)
        values.append((perf_counter_ns() - start) / 1000)
        assert result
    return f"{median(values):9.1f}/{sorted(values)[int(.95*n)]:9.1f}"


def group(size, hours, days):
    with TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)):
        log = GroupLog("fixture", "1"*64)
        mem = DailyMemory(log)
        t = local_time().replace(microsecond=0)
        with log.open() as stream:
            for i in range(size):
                at = t - timedelta(hours=hours * (size-i) / size)
                row = dict(text=f"第{i}条，明天要去西湖玩，带几瓶水？", observed_at=at.isoformat(), source="live")
                stream.write(packet(row)+b"\n")
        for i in range(1, days+1):
            at = t-timedelta(days=i)
            path, _ = mem.day(at.date())
            path.write_bytes(packet({"00":{"points":[{"at":at.isoformat(),"text":"行程摘要"}]}}))
            path.chmod(0o600)

        def arriving(i):
            text = f"第{i}条新提问，早点出发好不好？"
            log.append(text)
            raw, notes = mem.context(local_time())
            assert raw[-1] == text and len(notes) == days
            return raw

        cold = measure(lambda _: DailyMemory(GroupLog("fixture", "1"*64)).context(t), 7)
        raw, notes = mem.context(t)
        assert len(raw) == int(size*min(6/hours, 1)) and len(notes) == days
        repeated = measure(lambda _: mem.context(t), 61)
        stream = measure(arriving, 61)
        print(f"{size:6} {hours:3} {days:3} {cold}   {repeated}   {stream}",flush=True)


if __name__ == "__main__":
    print("  rows   h day      open μs p50/p95     repeated μs p50/p95    append+read μs p50/p95")
    for case in ((186,6,1), (1200,72,3), (12000,72,3), (12000,72,30)):
        group(*case)
