# Daily Task

把今天能做的事写进日记。短期任务勾选一次就结束，长期任务勾选只记录当天推进。命令行、全屏终端和 macOS 桌面版共用本地数据，不需要账号或网络服务。

![Daily Task 桌面版，使用示例数据](preview.png)

## 安装

需要 Python 3.10+（包含 sqlite3、curses），终端支持 UTF-8。macOS 桌面版需要 macOS 14+ 和 Xcode Command Line Tools。Linux 可使用 CLI/TUI。只有不带编号的 `task done` 多选菜单需要 `fzf`。

```sh
git clone https://github.com/sadkf/daily-task.git
cd daily-task
python3 install.py --gui --schedule --root "$HOME/Daily"
export PATH="$HOME/.local/bin:$PATH"
task
```

只用终端：`python3 install.py`。安装程序在 `~/.local/bin/task` 写入启动器，引用本地仓库，**不要移动或删除源码目录**。如需让 PATH 永久生效，请把上面的 `export` 放到 shell 配置中。已安装 Taskwarrior 或 Go Task？先用 `type -a task` 确认命令优先级，也可以不安装，直接 `python3 daily_task.py`。

- `--gui` 本地编译并临时签名 `~/Applications/Daily Task.app`。启动：`task gui`，或用 Spotlight 搜索 Daily Task。更新代码后退出应用，重新运行安装命令以更新 GUI 内置引擎。
- `--schedule` 注册当前用户的 macOS LaunchAgent，登录及每日 00:01 同步。其他系统可自行定时运行 `task sync`。
- `--root` 设置日记目录，默认 `~/Daily`。文件路径为 `YYYY/MM/YYYY-MM-DD.md`。建议先用空目录试用。不同的日记库请配套使用独立的数据库，不要直接混用任务编号。

## 使用

`task` 在终端打开 TUI。↑↓ 或 j/k 移动，回车显示适用操作，Esc 返回，`?` 查看帮助，`q` 退出。`task ls` 只打印列表。

| 动作 | TUI | macOS 窗口内 | CLI 示例 |
|---|---|---|---|
| 新建 | a | ⌘N | `task add 买咖啡` / `task add -l 学习日语` |
| 搜索 / 刷新 | / 或 r | ⌘F / ⌘R | `task ls -a` / `task sync` |
| 完成短期 / 长期打卡 | 空格 | ⌘Enter | `task done 1` / `task log 2` |
| 改名 | e | ⌘E | `task edit 2 每天学日语` |
| 记录推进 | l | ⌘L | `task log 2 学完第一课` |
| 添加子任务 | c | ⇧⌘N | `task add -p 2 复习词汇` |
| 开始 / 查看历史 | s / h | 详情页 | `task start 1` / `task show 2` |
| 等外部条件 | b | ⌘B | `task block 1 等待回复 --check 3d` |
| 休眠 / 唤醒 | z / w | ⌥⌘Z / ⇧⌘W | `task sleep 1 下周一` / `task wake 1` |
| 设置依赖 | t | 更多 | `task wait 4 1 3` |
| 转为长期 / 短期 | 回车菜单 | 更多 | `task long 1` / `task short 1` |
| 正式结束 | d | 更多 | `task done 2` |

**长期任务用 `log` 打卡，`done` 会正式结束。** 有未完成子任务时不能结束父任务。子任务完成会记作父任务当天的推进。等待多个任务时，全部完成后才解除等待。手动唤醒会清除原有等待条件。日期支持明天、3天、下周一、YYYY-MM-DD 等。

## 任务闹铃（macOS）

运行 `python3 install.py --gui --schedule` 安装或更新桌面版和后台调度。旧版用户更新前请退出旧窗口。每个任务可设一个本地时间，默认关闭。

- 终端选中任务按 `m`，可选预设时间、自定义或关闭。桌面版用铃铛按钮或 `⌘T`，新建任务时也可以开启。
- `task alarm 2 08:30` 设置或修改，`task alarm 2 off` 关闭。也可以直接 `task add -p 1 -r 工作日 --alarm 08:30 背单词`。
- 短期任务在完成前每天提醒；长期项目当天推进后跳过；周期打卡只在计划日提醒。已完成、已打卡、阻塞、休眠、父任务暂停都不会响。请先保存 Markdown，调度器会在响铃前读取勾选状态。
- 同一分钟的提醒合并，播放约 10 秒系统 Glass 声音。可选 `brew install alerter` 支持点通知停止，否则使用系统通知。仅停止响铃不等于完成任务。通知会展示任务标题，请按需调整锁屏通知隐私。
- 无需保持 GUI 打开。LaunchAgent 每分钟检查一次，依赖已登录的 macOS 用户会话，不会主动唤醒电脑；同日错过不足 5 分钟可补响。超过时间、跨日或已跳过的提醒不补响。音量和通知显示受系统设置影响。不会写入手机或系统日历。

## 周期打卡

- **独立打卡**：终端按 `a` 选「独立打卡」，或桌面按 `⌘N` 选「周期打卡」。
- **长期项目下的打卡**：选中项目按 `c` 或 `⇧⌘N`。一次性子任务只做一次；打卡子任务可以选每天、工作日（周一至周五）、周一三五或自选星期。终端自选用空格多选，回车保存。普通任务也可以通过菜单转为打卡。
- **打卡**：空格、`⌘Enter`、Daily 中勾选并保存均可。同日重复打卡只计一次。项目下任一打卡完成都会记录父项目当天推进。项目暂停期间不安排打卡；结束项目会同时结束下属打卡，未完成的一次性子任务则需先处理。
- **统计**：终端 `h`、桌面详情或 `task show` 查看最近七天、连续次数及完成率。统计按计划日计算，跳过休息日与暂停日。今天计入分母，但当天尚未打卡不会提前中断连续次数。未打卡的日期不会堆积到次日。修改重复规则不重算过去的计划。

```sh
task add -r 每天 喝水
task add -p 2 -r 工作日 复习词汇
task add -r 周一三五 跑步
task repeat 3 1,4,7  # 修改为周一、四、日
task done 3          # 周期任务只完成当天
task stop 3          # 永久结束，保留记录
```

## Daily 与数据

仅处理带专用 HTML 注释的复选框，普通待办不会自动纳入。不要删除行尾的编号标记。在编辑器勾选后**保存**，下次同步生效；打开日记前可先执行 `task sync`。桌面版切回前台时会同步，也可手动刷新。不要用编辑器的过期缓冲区覆盖外部更新。

- 休眠或阻塞的任务不进入当天待办。跟进提醒勾选后只清除提醒，不结束原任务。
- 活跃的长期任务有未完成子任务时按项目分组，否则展示单独的每日打卡项。自动结转只写今天，不补写过去日期。
- SQLite、历史和日记路径设置在 `~/.local/share/daily-task/`，数据为明文。备份请同时保存该目录和 Markdown 日记，日记本身无法恢复所有历史和依赖。`DAILY_TASK_STATE`、`DAILY_TASK_ROOT` 可覆盖目录，测试时请同时指定。
- `python3 -m unittest -v` 在临时目录测试。GUI 通过本地子进程调用同一引擎，不开放网络端口。

## 卸载

如果启用了定时同步，先运行 `launchctl bootout gui/$(id -u)/io.local.daily-task` 和 `launchctl bootout gui/$(id -u)/io.local.daily-task.alarms`，再移除 `~/Library/LaunchAgents/` 下对应的 `io.local.daily-task.plist` 和 `io.local.daily-task.alarms.plist`。确认路径是本工具后，删除 `~/.local/bin/task` 与 `~/Applications/Daily Task.app`。卸载不需要删除数据库和日记。

MIT License
