"""
设计：
1. 子 Agent 看不到主对话。 它的上下文里只有一段 system prompt 和一段任务说明。
    好处是干净、便宜；代价是主 Agent 必须把任务写清楚，因为子 Agent 不知道你们之前聊过什么。
2. 分两种：explore 和 worker。 explore 只拿只读工具，用来查资料、读代码；
    worker 能写文件、跑命令，但每个有副作用的操作，照样走第 3 课的权限检查，确认请求直接发给你。
3. 只允许一层。 子 Agent 不能再派子 Agent。层数一多，成本成倍增长，出了问题也很难追。
    定时任务、计划这类工具，子 Agent 也拿不到。
4. 并行只给只读的。 几件互不相关的调查可以同时派出去；写文件的活一次只做一件。
    原因第六节会讲：并行写，比并行读难得多。
"""

from concurrent.futures import ThreadPoolExecutor

from tools import TOOLS
from permissions import TOOL_RISK, Risk
from tools import tool

MAX_DEPTH = 1
SUB_MAX_STEPS = 15
MAX_PARALLEL = 3
RESULT_LIMIT = 3000
NEVER_FOR_SUB = {
    "delegate",
    "delegate_parallel",
    "schedule_task",
    "cancel_task",
    "list_tasks",
}
SUB_SYSTEM = (
    "你是一个子agent，被主agent派来完成一件具体的事情"
    "你看不到主agent和用户之前的对话，只能根据下面的任务说明行动"
    "完成后用简洁的文字汇报结论，写清楚依据（读了哪些文件、看到了什么），"
    "不要输出大段原文，做不到就直接说明原因。"
)


def toolset(kind):
    """
    explore：只拿只读工具；
    worker：除了派生和定时之外的全部工具；
    """
    names = set(TOOLS) - NEVER_FOR_SUB
    if kind == "explore":
        names = {n for n in names if TOOL_RISK.get(n) is Risk.SAFE}
    return names


def _spawn(task, kind, parent, client, model, log, idx=None):
    from agent import Session, run

    tag = f"子agent{"" if idx is None else idx}"
    sub = Session(
        f"{parent.name}/{tag}",
        ask=parent.perms.ask,
        persist=False,
        tools=toolset(kind),
        system=SUB_SYSTEM,
        depth=parent.depth + 1,
    )
    try:
        result = run(
            sub,
            task,
            client,
            model,
            log=lambda m: log(f"    [{tag}] {m}"),
            max_steps=SUB_MAX_STEPS,
        )
    except Exception as error:
        print(f"[Error]:{error}")
        return f"[{tag} 出错] {type(error).__name__}: {error}"
    if len(result) > RESULT_LIMIT:
        result = result[:RESULT_LIMIT] + "\n... (子agent的结论过长，已截断)"
    return f"[{tag} 的结论]\n{result}"


@tool(
    name="delegate",
    description=(
        "把一件边界清楚的子任务交给一个子 Agent。它有独立的上下文，看不到当前对话，"
        "所以 task 里要写清目标、范围和希望交回的格式。"
        "kind=explore 只能读（查资料、读代码、找文件），kind=worker 还能写文件和执行命令，"
        "每个有副作用的操作照样需要用户确认。适合：要读很多内容但只需要结论的任务。"
    ),
    parameters={
        "type": "object",
        "properties": {
            "task": {"type": "string", "description": "完整的任务说明"},
            "kind": {"type": "string", "enum": ["explore", "worker"]},
        },
        "required": ["task"],
    },
)
def delegate(task, kind="explore"):
    try:
        parent, client, model, log = _current()
    except RuntimeError as e:
        return f"Error: {e}"
    return _spawn(task, kind, parent, client, model, log)


@tool(
    name="delegate_parallel",
    description=(
        f"同时派出多个只读子 Agent（最多 {MAX_PARALLEL} 个），各自完成一件互不依赖的调查，"
        "返回所有结论。tasks 是任务说明的列表。只能读，不能写。"
    ),
    parameters={
        "type": "object",
        "properties": {"tasks": {"type": "array", "items": {"type": "string"}}},
        "required": ["tasks"],
    },
)
def delegate_parallel(tasks):
    try:
        parent, client, model, log = _current()
    except RuntimeError as e:
        return f"Error: {e}"
    if not tasks:
        return "Error: tasks 不能为空"
    if len(tasks) > MAX_PARALLEL:
        return f"Error: 一次最多 {MAX_PARALLEL} 个子 Agent，你给了 {len(tasks)} 个"
    with ThreadPoolExecutor(MAX_PARALLEL) as pool:
        futures = [
            pool.submit(_spawn, t, "explore", parent, client, model, log, i + 1)
            for i, t in enumerate(tasks)
        ]
        return "\n\n".join(f.result() for f in futures)
