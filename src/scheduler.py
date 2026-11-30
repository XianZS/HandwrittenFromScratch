# 导入 JSON 模块，用于读写任务文件
import json

# 导入正则模块，用于解析时间规则
import re

# 导入 UUID 模块，用于生成任务唯一 ID
import uuid

# 导入 datetime 和 timedelta，用于时间计算
from datetime import datetime, timedelta

# 导入 Path，用于路径操作
from pathlib import Path

# 从 context 导入状态目录，该目录位于工作区外
from context import STATE_DIR  # 第 4 课定义的状态目录，在工作区之外，Agent 不能直接改

# 从 tools 导入 tool 装饰器/对象，用于注册工具
from tools import tool

# 定义任务文件路径为状态目录下的 tasks.json
TASKS_FILE = STATE_DIR / "tasks.json"
# 定义最小定时间隔为 5 分钟
MIN_INTERVAL = timedelta(minutes=5)
# 定义最多允许的任务数量为 20
MAX_TASKS = 20
# 定义可预授权的工具集合，run_shell 不允许预授权
PREAUTHORIZABLE = {"fetch_url", "write_file"}  # run_shell 不能预授权
# 定义心跳正常返回的常量字符串
HEARTBEAT_OK = "HEARTBEAT_OK"

# 用字典记录当前对话的 chat_id，由 bot.py 设置
CURRENT = {"chat_id": None}  # 当前正在对话的聊天，由 bot.py 设置


# 定义计算下一次运行时间的函数
def next_run(spec, after):
    # 函数文档：说明支持的时间规则格式
    """支持两种写法：every 30m / every 2h / daily 09:00"""
    # 去除首尾空格并转换为小写
    spec = spec.strip().lower()
    # 匹配 every N m/h 格式的时间规则
    m = re.fullmatch(r"every\s+(\d+)\s*([mh])", spec)
    # 如果匹配成功
    if m:
        # 提取数字部分并转为整数
        n = int(m[1])
        # 根据单位是分钟还是小时计算时间间隔
        delta = timedelta(minutes=n) if m[2] == "m" else timedelta(hours=n)
        # 检查计算出的间隔是否小于最小间隔
        if delta < MIN_INTERVAL:
            # 间隔过小则抛出异常
            raise ValueError(f"间隔不能小于 {MIN_INTERVAL}")
        # 返回 after 加上间隔后的时间
        return after + delta
    # 匹配 daily HH:MM 格式的时间规则
    m = re.fullmatch(r"daily\s+(\d{1,2}):(\d{2})", spec)
    # 如果匹配成功
    if m:
        # 提取小时和分钟并转为整数
        h, mi = int(m[1]), int(m[2])
        # 校验小时和分钟是否在合法范围内
        if h > 23 or mi > 59:
            # 时间不合法则抛出异常
            raise ValueError("时间不合法")
        # 将 after 的时分秒替换为指定时间
        t = after.replace(hour=h, minute=mi, second=0, microsecond=0)
        # 如果该时间已过则推迟到明天，否则返回当天时间
        return t if t > after else t + timedelta(days=1)
    # 无法识别规则时抛出异常并提示支持的格式
    raise ValueError(
        f"看不懂的时间规则：{spec!r}，支持 every 30m / every 2h / daily 09:00"
    )


class Scheduler:
    def __init__(self, path=TASKS_FILE, now=datetime.now):
        self.path = Path(path)
        self.now = now
        self.tasks = (
            json.loads(self.path.read_text("utf-8")) if self.path.exists() else []
        )

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.tasks, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(self.path)  # 原子替换：写一半崩溃也不会留下坏文件

    def add(self, spec, prompt, chat_id, allow=(), kind="task"):
        if len(self.tasks) >= MAX_TASKS:
            raise ValueError(f"最多 {MAX_TASKS} 个任务")
        bad = set(allow) - PREAUTHORIZABLE
        if bad:
            raise ValueError(f"这些工具不能预授权：{', '.join(sorted(bad))}")
        task = {
            "id": uuid.uuid4().hex[:6],
            "spec": spec,
            "prompt": prompt,
            "chat_id": chat_id,
            "allow": sorted(allow),
            "kind": kind,
            "next_run": next_run(spec, self.now()).isoformat(timespec="seconds"),
        }
        self.tasks.append(task)
        self._save()
        return task

    def remove(self, task_id, chat_id=None):
        before = len(self.tasks)
        self.tasks = [
            t
            for t in self.tasks
            if not (t["id"] == task_id and (chat_id is None or t["chat_id"] == chat_id))
        ]
        self._save()
        return len(self.tasks) < before

    def due(self):
        now = self.now()
        return [t for t in self.tasks if datetime.fromisoformat(t["next_run"]) <= now]

    def mark_started(self, task):
        # 从"现在"算下一次，而不是从原定时间算：停机期间错过的不补跑
        task["next_run"] = next_run(task["spec"], self.now()).isoformat(
            timespec="seconds"
        )
        self._save()


SCHED = None


def get_scheduler():
    global SCHED
    if SCHED is None:
        SCHED = Scheduler()
    return SCHED


def make_task_ask(task):
    """无人值守：只放行创建任务时预授权过的工具"""
    allowed = set(task.get("allow", []))

    def ask(name, args):
        if name in allowed:
            return "y", ""
        return "n", "这是无人值守的定时任务，该操作没有被预授权"

    return ask


HEARTBEAT_PROMPT = (
    f"这是一次例行检查。按下面的要求检查；如果没有任何需要告诉用户的内容，"
    f"只回复 {HEARTBEAT_OK}，不要回复其他任何文字。\n要求："
)


def task_input(task):
    head = f"[定时任务 {task['id']}，无人值守，需要确认的操作会被拒绝]\n"
    if task["kind"] == "heartbeat":
        return head + HEARTBEAT_PROMPT + task["prompt"]
    return head + task["prompt"]


@tool(
    name="schedule_task",
    description=(
        "创建一个定时任务，到时间后 Agent 会在无人值守的情况下执行 prompt，并把结果发给用户。"
        "spec 写法：every 30m / every 2h / daily 09:00。"
        "kind=heartbeat 表示例行检查，没有需要汇报的内容时不打扰用户。"
        "allow 是逗号分隔的预授权工具，只能从 fetch_url、write_file 中选，可以为空。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "spec": {"type": "string"},
            "prompt": {"type": "string"},
            "kind": {"type": "string", "enum": ["task", "heartbeat"]},
            "allow": {"type": "string"},
        },
        "required": ["spec", "prompt"],
    },
)
def schedule_task(spec, prompt, kind="task", allow=""):
    if CURRENT["chat_id"] is None:
        return "Error: 只能在消息渠道里创建定时任务"
    allow_set = {a.strip() for a in allow.split(",") if a.strip()}
    try:
        t = get_scheduler().add(spec, prompt, CURRENT["chat_id"], allow_set, kind)
    except ValueError as e:
        return f"Error: {e}"
    return f"已创建任务 {t['id']}，下次执行：{t['next_run']}"


def format_tasks(tasks):
    if not tasks:
        return "当前没有定时任务。"
    return "\n".join(
        f"{t['id']}  {t['spec']}  下次 {t['next_run']}  "
        f"{'[心跳] ' if t['kind'] == 'heartbeat' else ''}{t['prompt'][:40]}"
        + (f"  预授权：{','.join(t['allow'])}" if t["allow"] else "")
        for t in tasks
    )


@tool(
    "list_tasks", "列出当前聊天的所有定时任务。", {"type": "object", "properties": {}}
)
def list_tasks():
    return format_tasks(
        [t for t in get_scheduler().tasks if t["chat_id"] == CURRENT["chat_id"]]
    )


@tool(
    "cancel_task",
    "取消一个定时任务。",
    {
        "type": "object",
        "properties": {"task_id": {"type": "string"}},
        "required": ["task_id"],
    },
)
def cancel_task(task_id):
    ok = get_scheduler().remove(task_id, CURRENT["chat_id"])
    return f"已取消 {task_id}" if ok else f"Error: 没有找到任务 {task_id}"
