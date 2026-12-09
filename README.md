# HandwrittenFromScratch

一个手写的 Agent harness，没引框架。核心就是一个 `messages` 列表加一个 while 循环，工具、权限、上下文、渠道、定时任务都是往这个循环上挂的。

写它的原因很实际：平时用现成的 Agent 工具，知道怎么配，但说不清里面一层层在干什么。索性自己写一遍，每一块都能单独拎出来看。所以提交记录基本就是开发顺序，从最裸的循环开始，一次加一个东西。

代码量不大，所有文件都读得完。

## 开始

需要 Python 3.12 以上。`context.py` 和 `subagent.py` 里用了 3.12 才允许的 f-string 写法（表达式里再出现同一种引号），3.11 会直接报语法错误。

依赖就两个：

```bash
pip install openai python-dotenv
```

没建 requirements.txt，就这么两个包，暂时懒得建。

根目录放一个 `.env`：

```
BASE_URL=https://api.deepseek.com/v1
API_KEY=sk-xxxx
MODEL_NAME=deepseek-chat
```

接口只要兼容 OpenAI 的 `chat.completions` 就行，换服务商改这三个值。

然后进 `src` 里跑：

```bash
cd src
python agent.py
```

这个 `cd` 不能省。工作区默认取 `os.getcwd()`，技能目录、`write_file` 落到哪、`run_shell` 在哪执行，全看它。在仓库根目录启动的话，`skills/` 找不到，写文件也会写到根上去。要换地方就设 `NAMI_WORKSPACE`。

走 Telegram 的话：

```bash
cd src
python bot.py
```

`.env` 里再加两个：

```
TG_BOT_TOKEN=123456:AA...
TG_ALLOWED_USERS=123456789
```

`TG_ALLOWED_USERS` 没配置的话程序直接退出，这是有意的。bot 挂在公网接口上，不设白名单等于谁都能指挥你的电脑。多个用户用逗号分开。

## 目录

```
src/
  agent.py         Session、主循环、run()
  tools.py         工具注册表和 5 个内置工具
  permissions.py   风险分级、工作区校验、人工确认
  context.py       工具结果截断、清理、摘要、会话落盘
  skills.py        扫描技能目录，提供 load_skill
  telegram.py      长轮询收发消息、聊天内确认
  bot.py           渠道编排、/reset、执行到期任务
  scheduler.py     定时任务、心跳
  subagent.py      子 Agent（没接完）
  mcp_client.py    MCP 客户端（草稿）
  skills/          技能，目前只有 git-commit
  sessions/        会话记录
  tasks.json       定时任务
```

`sessions/` 和 `tasks.json` 的位置跟 `NAMI_STATE_DIR` 走，默认在 `~/.nami-agent`。我本机把它指到了 `src`，所以这两个东西会出现在仓库里，也跟着进了 git。正常用建议不设这个变量，省得聊天记录被提交。

## 一轮对话是怎么走的

1. 用户输入 append 到 `messages`。
2. 根据上一次请求的 token 数决定要不要清旧工具结果或者压成摘要（现在这段没真正生效，见后面）。
3. 把 `messages` 和全部工具 schema 发给模型。
4. 模型没有 `tool_calls`，本轮结束，返回内容。
5. 有就一个个走 `handle_call`：解析 JSON 参数 -> 权限检查 -> 执行。
6. 结果截断后以 `role: tool` 回填，连同 `tool_call_id`，继续下一轮。

最多 20 步。到上限就停下，把“达到上限”当结果返回，不假装任务完成。

## 几个当时想清楚的地方

工具结果在进 `messages` 之前就截断，留头留尾。命令报错和最终结果通常都在末尾，只留开头会丢关键信息。

清理和摘要是两个成本档位。清旧结果不花钱，但细节就没了；摘要要再调一次模型，但能留住目标、结论和文件路径。压缩的切分点选在 user 消息上，因为 assistant 的 `tool_calls` 和后面的 tool 结果是一对，从中间切开消息就废了。

确认界面展示的是真实参数，不是模型的自我描述。模型可以说“我就看一眼”，但 `render_call` 里显示的是实际要执行的命令、要写的文件内容。人判断的应该是那个。

技能目录对 Agent 只读。技能本质上是给 Agent 的操作说明，能改技能等于能改自己的行为边界。

定时任务执行前先标下一次时间，再跑。中途崩了不会在下一轮被当成“还没跑”重新执行；下一次从当前时间算，停机期间错过的就错过了，不补。

子 Agent 只允许一层，并行的只给只读任务。写操作并行起来冲突和确认请求都是一团乱，读可以随便并发。

## 权限

三个等级：

| 等级 | 工具 | 行为 |
| --- | --- | --- |
| SAFE | `list_dir`、`read_file`、`load_skill`、`list_tasks` | 直接执行 |
| CONFIRM | `write_file`、`run_shell`、`fetch_url`、`schedule_task`、`cancel_task` | 问一次 |
| DENY | 目前没有工具用 | 直接拒绝 |

确认时可以回 y、n 或 a。`a` 只对 `write_file` 有效，表示这个会话里不再问写文件。拒绝时可以带一句原因，会原样转给模型，让它换种做法。

硬规则在询问之前：路径必须在工作区内（`..` 和软链接都会先 resolve 再判断），技能目录不许写，shell 命令里匹配到 `rm -rf /`、`sudo`、`mkfs` 这类模式直接拒。

`run_shell` 不是沙箱。它只是把 cwd 放在工作区，命令本身想去哪去哪，黑名单也只挡了最明显的几种。真要用它跑不可信的东西，得自己套容器。

## 技能

一个技能就是一个目录，里面放 `SKILL.md`，开头是 frontmatter：

```
---
name: git-commit
description: 按团队规范写 git 提交信息。用户要求提交代码或写 commit message 时使用。
---
```

系统提示里只放名字和 description，正文等模型判断需要时再调 `load_skill` 读进来。这样技能多起来也不会把上下文撑爆，而且正文里的指令只在用得上的时候才生效。

加技能不用改代码，建目录、写文件、重启进程就行。没有 description 的会被跳过。

## 定时任务

只认两种写法：`every 30m`（也支持小时）和 `daily 09:00`。间隔不能小于 5 分钟。时间解析的几条断言在 `test.py` 里，`python test.py` 直接跑。

任务存在 `tasks.json`，到点后用一个不落盘的新会话执行，只放行创建时写进 `allow` 的工具，可选的就 `fetch_url` 和 `write_file`。`run_shell` 不允许预授权：无人值守的时候没人能确认，干脆不给。

`kind=heartbeat` 是例行检查，模型觉得没事就只回 `HEARTBEAT_OK`，不往聊天里发消息。

这组工具是 `bot.py` 导入 `scheduler` 的时候才注册的，所以 CLI 里没有 `schedule_task`，只有 Telegram 那边能用。

## 现在还没弄好的

- 子 Agent 没接上。`subagent.py` 里的 `_current()` 还没写，也没有地方 import 这个模块，所以 `delegate` 根本不会出现在工具列表里。`Session.tools` 的过滤也还没在主循环生效，explore 子 Agent 并不会真的被限制成只读。这部分先当设计稿看。
- MCP 只是骨架。`mcp_client.py` 里 `MCPError` 的来源、`TOOLS`、`TOOL_RISK`、`STATE_DIR` 都没接，`PROTOCOL_VERSION` 也写成了浮点数（协议里是版本日期字符串）。`_readline` 超时后线程还会一直挂在 `readline` 上。
- 上下文的后两层现在进不去。重构成 `Session` 之后，`_loop` 只更新了 `session.prompt_tokens`，判断用的还是全局 `usage`，它一直是 0。也就是说目前只有第一层截断在起作用。
- 两个工具的参数声明对不上：`write_file` 的 schema 写成了大写的 `Path`，函数签名是 `path`；`fetch_url` 声明了空参数，模型不知道要传 `url`。

## 协议

Apache-2.0，见 [LICENSE](LICENSE)。
