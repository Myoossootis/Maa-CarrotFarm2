# 微信聊天与游戏后台执行的隔离方案

## 2026-12-15 · Windows 工作台 0.24.0

当前采用“只读跟踪 + 单独启动业务”的方式。模拟器路线已停用，Windows 子会话实验仍处于停止状态。本次验证包括离线回放与本机隐藏测试窗口，未连接微信或游戏。

- 打开工作台或重复运行启动脚本不会启动游戏。工作台不再主动恢复已最小化的同名程序。任务预检只接受既有、唯一、正常显示的游戏窗口。
- 个人跟踪只请求本地数据。用户手动读取共享看板时核对候选。实时预览单独连接，鼠标和键盘均为 Null，在连接和每次取帧前检查原窗口，换窗后丢弃结果。
- [统一取帧控制器](../tools/game_controller.py) 限定 FramePool 与两项 Null 输入。创建时绑定窗口句柄、进程和线程，连接和截图提交前、完成后各检查一次。操作入口再次核对 Maa 返回的窗口。宿主在检查间隙仍可能改变状态。
- 连续循环遇到明确的无候选或次数不足时跳过不必要的看板往返。对本人已接且无需升级的 UP，在两帧农场画面和独立的个人任务读数一致后直接继续。
- 业务输入在消息投递、按下与释放后的等待中，以约 25 毫秒为目标间隔采样前台句柄。命中游戏窗口时释放已按下的按键，恢复临时窗口状态，拒绝本次工作进程的新输入并保留未确认意图。聊天窗口本身不触发停止。只在动作前发现窗口变化时才能判断尚未按下。
- 采样可能漏掉短暂变化，无法归因于用户切窗还是宿主激活，也无法阻止首次切换。仍须先验证账号使用条件和当前客户端，另行进行真实并发测试。未通过前使用微信时建议只读跟踪。

运行 `.venv\Scripts\python.exe -B tools\probe_foreground_safe_click.py` 可独立复测消息通道。程序创建两个隐藏的 Win32 控件，仅从自己的消息队列核对坐标和按下、拖动、释放顺序，再销毁控件。本机验证点击 3 条、拖动 7 条消息全部到达子窗口，113 次采样中没有测试窗口激活。此项不覆盖 Chromium 或微信主动激活、遮挡和游戏内回执。

## 历史调研

2026-12-13 · 客户端 108 · 脚本 0.20.0 开发版 · **调研与设计，实机输入已停**

**结论**　现有同桌面方案在微信聊天期间出现过游戏抢前台。要让聊天和游戏持续并行，优先验证 Windows 子会话能否独立承载游戏。先确认微信登录、启动位置和本地读数能同时成立，再迁移执行器。当前没有证据证明同一微信账号能完成这一步。

验收看两件事。用户打开微信、输入中文、切换聊天时，游戏和脚本都不能抢焦点或盖住微信。与此同时，到期任务要按时执行并取得游戏回执。等待用户离开微信、把焦点抢回去、只在微信不活跃时点击，均不合格。

[问题证据](#问题证据) · [现有调用链](#现有调用链) · [方案选择](#方案选择) · [验证顺序](#验证顺序) · [目标结构](#目标结构) · [业务链路](#业务链路) · [验收矩阵](#验收矩阵)

## 问题证据

### 已观察到的现象

| 时间（北京时间） | 证据 | 能得出的结论 |
| --- | --- | --- |
| 12 月 13 日 16:54 至 20:38 | 本地 `.tmp/fg_steal/fg_*.json` 里有 12 份去重的前台变化事件。4 份结束时前台是游戏，其中 3 份从微信聊天切入。包含点击和拖动 | 只统计发生变化并留下记录的动作。没有总动作数，不能据此计算触发概率 |
| 21:42 | 上轮确认网络超时提示后，原游戏窗口销毁，微信打开的新窗口出现在前台 | 新窗口不会继承只加在旧窗口上的临时保护。超时确认和重新启动需要独立处理 |
| 21:53:27、21:53:30 | 上轮临时采样分别有 56/89、23/88 个样本的前台是游戏。两次输入结束时，前台都已离开游戏 | 仅在输入前后各看一次会漏掉中途切换。数字是采样点数，不能当成切换次数或持续时间 |
| 21:55:49 | 临时同时禁用顶层和渲染子窗，仍有 28/119 个样本命中游戏 | 继续叠加禁用、延长延迟不具备验收依据。该实验没有写入正式代码 |

[10 月的记录](PROGRESS_2026-10-15.md)已出现微信切到游戏而物理指针没动的情况。后续 11 次点击的对照组使用其他应用作为前台。[11 月的记录](LION_LOOP_2026-11-05.md)还显示同步消息触发过抢前台，不再走这条路径。

上表后两项来自上轮终端输出，未另存原始跟踪。历史文件可能含窗口标题，只留本机。这里的前台关联记录无法证明具体是微信哪个线程调用了哪个函数，也没有排除用户自行切窗。此次调研没有连接游戏、抓取画面、读取实时账号数据或重做点击实验。

### 三条不同的激活路径

1. **框架输入**。Maa 的 [5.13.1 消息输入](https://github.com/MaaXYZ/MaaFramework/blob/v5.13.1/source/MaaWin32ControlUnit/Input/MessageInput.cpp#L876-L912) 和 [6.0.0 消息输入](https://github.com/MaaXYZ/MaaFramework/blob/v6.0.0/source/MaaWin32ControlUnit/Input/MessageInput.cpp#L881-L917) 在按下时走 `send_activate()`，[底层实现](https://github.com/MaaXYZ/MaaFramework/blob/v6.0.0/source/MaaWin32ControlUnit/Input/InputUtils.h#L13-L28) 会投递或发送 `WM_ACTIVATE`。这条消息本身无法证明发生了系统前台切换。项目正式执行器已封堵这条原生输入路径。
2. **渲染子窗收到点击后的宿主行为**。项目把鼠标消息发往唯一的 `Chrome_RenderWidgetHostHWND`。上游 Chromium 的[子窗消息处理](https://github.com/chromium/chromium/blob/main/content/browser/renderer_host/legacy_render_widget_host_win.cc#L479-L505)会把事件交给父窗口的处理对象。[窗口激活代码](https://github.com/chromium/chromium/blob/main/ui/views/win/hwnd_message_handler.cc#L967-L990)显示，网页内容收到按下事件时可能主动调整窗口层级并请求前台。这能解释为什么绕开 Maa 原生点击后仍然出问题。微信实际宿主的实现和调用时序尚未证实。
3. **打开、重建和提示窗口**。桌面模板启动时会执行 [check_business_version](../tools/hud_task_runner.py)，内部 [ensure_open](../tools/game_launcher.py) 在没有游戏窗口时会请求微信启动。游戏重登也能另建窗口。两条路径都不经过点击保护。主界面第二次启动还可能恢复自身窗口。后续要把显式打开、业务执行和异常通知分开。

微软对 [PostMessage](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-postmessagew) 的保证止于消息入队。[WS_EX_NOACTIVATE](https://learn.microsoft.com/en-us/windows/win32/winmsg/extended-window-styles) 仍允许显式激活，[EnableWindow](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-enablewindow) 会引发窗口启用状态消息，临时保护只覆盖一段时间。[LockSetForegroundWindow](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-locksetforegroundwindow) 只能由前台进程调用，用户切换窗口后还会失效。微信在前台时，后台工作进程无法用它建立持久隔离。

[SetForegroundWindow 的限制](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setforegroundwindow)与前台进程、最近的输入及进程启动关系有关。记事本在前台时通过，不能外推到微信。禁止用抢回焦点、全局改注册表、绑输入队列、抢系统鼠标或改微信聊天窗样式补救。保留项目对客户端内部调用实验的封存约束。

## 现有调用链

```mermaid
flowchart TD
    A["Electron / app/ui.js"] --> B["desktop_bridge.Desktop"]
    B -->|界面状态| C["ledger / TaskRun.poll"]
    B -->|手动读数| D["decoded_runtime"]
    B -->|显式打开| O["game_launcher.request_open"]
    B -->|启动| E["hud_runtime.TaskRun"]
    E --> F["hud_task_runner / 预检与运行锁"]
    F -->|当前会检查并可能拉起| O
    F --> G["agent.production_actions"]
    H["Maa 自定义任务"] --> G
    G --> I["agent.cycle_bridge"]
    I --> J["ui_worker / 互斥、取消、输入限制"]
    J --> K["run_lion_loop / 选取与执行"]
    K --> D
    D --> M["read_only_game_state.cjs / 本地缓存与共享数据"]
    K --> N["LionUI、农场、牧场、磨坊、订单动作"]
    N --> P["Maa FramePool / 画面与控件"]
    N --> Q["maa_frame_normalize / 点击、拖动"]
    Q --> R["渲染子窗与宿主"]
    K --> S["任务、预算与操作回执"]
    S --> C
```

- [桌面桥](../tools/desktop_bridge.py) 的 `poll` 读取运行状态、回执和已排队的结果。界面读数、监控画面、业务输入是三条路径。主界面保持打开不等于正在点击。
- [实时监控](../tools/capture_current_frame_with_maa.py) 还可以单独创建 FramePool。5.13.1 的[控制器选型](https://github.com/MaaXYZ/MaaFramework/blob/v5.13.1/source/MaaWin32ControlUnit/Manager/Win32ControlUnitMgr.cpp#L100-L102)实际包含伪最小化处理。[实现](https://github.com/MaaXYZ/MaaFramework/blob/v5.13.1/source/MaaWin32ControlUnit/Screencap/PseudoMinimizeHelper.cpp#L82-L145)在窗口最小化时可能设置透明和点击穿透，再以 `SW_SHOWNOACTIVATE` 恢复。这个动作会改变窗口状态，尚无证据把本轮正常尺寸下的焦点切换归因于它。后续在绑定和每次取帧前检查状态，监控复用同一帧源，避免第二个控制器改样式。
- [ui_worker](../tools/ui_worker.py) 安装输入限制并取得或继承运行锁。[maa_frame_normalize](../tools/maa_frame_normalize.py) 的 `post_click_normalized` 和 `post_swipe_normalized` 负责坐标换算，向唯一的渲染子窗投递移动、按下、抬起。无法定位子窗时禁止改投顶层窗。当前使用临时样式与禁用保护，结束时只比较前后台句柄。
- [lion_wait.background](../tools/lion_wait.py) 已不按微信进程名暂停。它仍会在游戏位于前台、最小化或无有效前台时等待。若宿主先激活游戏，脚本随后才等，这时用户的输入已经受到影响。
- 对 `tools/` 和 `agent/` 顶层 127 个 Python 文件做静态语法树扫描，排除封存实验。找到 25 处 `Win32Controller` 构造，24 个文件共 51 处标准化点击、14 处标准化拖动，含独立诊断工具。没有发现直接调用 `SetForegroundWindow` 的 Python 调用点。统计不涵盖动态别名、原生库内部调用或宿主行为。
- [本地读取](../tools/read_only_game_state.cjs) 依赖 Windows 用户目录、共享数据和常驻读取进程。[进程枚举](../tools/read_only_memory.py) 没有把目标 Windows 会话设为唯一边界。因此只换截图和点击组件，可能出现“看的是子会话，读的是主会话”。任何迁移都要一起绑定窗口和数据来源。

## 方案选择

| 路线 | 对微信聊天的影响 | 复用成本与判断 |
| --- | --- | --- |
| 本机 Windows 子会话，游戏和执行器同驻 | 进程和窗口确实落在独立会话时，可把游戏激活限制在子桌面。宿主回到主桌面启动、登录互斥仍会破坏目标 | **首先验证**。保留 Windows 读取和 Maa 窗口输入，不启用主桌面接管 |
| 独立 Windows 虚拟机或另一台 Windows 设备 | 桌面和应用数据可独立，隔离更强。若微信限制同一账号同时登录两台电脑，仍无法靠此解决 | 子会话受同一用户目录或单实例限制时再评估。需单独核对登录、图形渲染、资源和授权，不自动启用虚拟化 |
| 同一会话的 Maa AnchoredTouch | 可沿用当前登录。合成触控与原来的鼠标消息走不同路径，遮挡时会临时改变游戏层级，有闪烁和输入干扰风险 | 仅用专用测试桌面做对照，验证触控支持、遮挡和并发输入。未验证前禁止在用户聊天环境试点 |
| 同一会话的渲染子窗消息 | 已发生短暂抢焦点。宿主窗口依然能主动激活 | 仅用于对照诊断。改延时、重发、用微信活跃度控制执行均不满足目标 |
| Win+Tab 新桌面、另一个显示器、移出屏幕 | 窗口分组或位置变化，没有建立独立会话。弹窗和重建仍是风险 | 不作为隔离方案。[Windows 虚拟桌面接口](https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nn-shobjidl_core-ivirtualdesktopmanager) |
| 已有公开的可访问控件接口 | 若控件提供语义操作，部分按钮可以不投递鼠标消息。仍需验证激活行为和拖动覆盖率 | 未核实游戏画布有可用的 [Invoke 等控件模式](https://learn.microsoft.com/en-us/windows/win32/winauto/uiauto-implementinginvoke)。不作为完整方案 |
| 真实移动设备 | 可以隔离电脑输入，但要独占设备上的游戏画面 | Windows 本地读数无法直接沿用。若官方登录方式无法兼容两个电脑会话，再讨论这条路线 |

普通 Win+Tab 桌面和 Windows 本机 RDP 子会话是不同机制。[微软的会话模型](https://learn.microsoft.com/en-us/windows/win32/termserv/terminal-services-sessions)给每个远程桌面会话分配独立的交互窗口站。[子会话](https://learn.microsoft.com/en-us/windows/win32/termserv/child-sessions)依附当前 Windows 用户，同一时间只能有一个处于活动连接状态，注销父会话也会结束子会话。微软的[画中画运行说明](https://learn.microsoft.com/en-us/power-automate/desktop-flows/run-desktop-flows-pip)还列出单实例、用户配置及自动启动应用等限制。

**登录能力尚无证据。** 没有查到腾讯对《萝卜家园2》在同一微信账号下跨两个 Windows 会话并行运行的公开保证，也未找到可把现有小游戏窗口迁入子会话的受支持入口。不能假定同一 Windows 用户会共享可用的微信登录。不要同时打开两份相同的微信数据目录，不复制登录文件，不绕过单实例限制。若官方启动路径会把游戏交还主桌面、要求退出当前聊天或共用可写数据目录，就淘汰该路径。若限制来自账号，换一台 Windows 机器也要重新判定。

### 保留现有登录的备选实验

本机 5.13.1 已具备 [AnchoredTouch](https://github.com/MaaXYZ/MaaFramework/blob/v5.13.1/docs/en_us/2.4-ControlMethods.md#L115-L120)。它用合成触控处理点击与拖动，绕开当前鼠标按下路径，值得在没有微信的验证环境用模拟画布比较。它不支持滚轮，不能解决宿主主动重建。目标被遮挡时，[命中处理代码](https://github.com/MaaXYZ/MaaFramework/blob/v5.13.1/source/MaaWin32ControlUnit/Input/AnchoredTouchInput.cpp#L1008-L1065)会以极低透明度临时置顶。即便键盘焦点保持不变，闪屏、遮挡、误触也属于失败。

先覆盖无遮挡、聊天测试窗完全遮挡、拖动中遮挡和输入法候选窗四种情况。对照项目当前消息输入和合成触控，在专用环境测清成功率、有效点击位置和用户输入干扰。不要直接解除正式执行器对 Maa 原生输入的封堵。若需要用户挪走聊天窗、留出固定屏幕区域或停止打字，放弃该路线。即使对照通过，仍要单测宿主重启、弹窗与长时间运行。

### Maa 版本与本机条件

| 项目 | 核查结果 |
| --- | --- |
| 现有依赖 | [requirements.txt](../tools/requirements.txt) 与本地包均为 5.13.1，没有随包的 IPC 子会话 Provider |
| [稳定版 6.0.0](https://github.com/MaaXYZ/MaaFramework/releases/tag/v6.0.0) | [焦点修复 #1646](https://github.com/MaaXYZ/MaaFramework/pull/1646) 处理游戏自有窗口已在前台时的重复切换。不能据此保证微信聊天与游戏并行 |
| [6.1.0-beta.1](https://github.com/MaaXYZ/MaaFramework/releases/tag/v6.1.0-beta.1) 与 [beta.2](https://github.com/MaaXYZ/MaaFramework/releases/tag/v6.1.0-beta.2) | beta.1 引入 IPC 和 Windows 子会话 Provider，beta.2 有[集成指南](https://github.com/MaaXYZ/MaaFramework/blob/v6.1.0-beta.2/docs/zh_cn/2.5-IPC%E6%8E%A7%E5%88%B6%E5%99%A8.md)。目前只考虑独立验证环境，生产依赖保持不变 |
| Windows | 本机 Windows 10 专业版 22H2。[WTSIsChildSessionsEnabled](https://learn.microsoft.com/en-us/windows/win32/api/wtsapi32/nf-wtsapi32-wtsischildsessionsenabled) 查询成功，返回未启用。未尝试创建会话。首次启用可能触发系统授权及 Windows 身份验证 |

只在内存中核对 [PyPI 6.0.0](https://pypi.org/project/MaaFw/6.0.0/) 和 [6.1.0b2](https://pypi.org/project/MaaFw/6.1.0b2/) 的 Windows x64 wheel，逐包按 PyPI 元数据校验大小及 SHA-256。仅后者同时包含 `MaaControllerProvider.exe`、`MaaIpcControlUnit.dll` 和 Python 的 `start_win32_child_session_provider`。没有安装或加载这两个包中的程序。

[官方 Provider](https://github.com/MaaXYZ/MaaFramework/blob/v6.1.0-beta.2/docs/en_us/2.5-IpcController.md) 面向整个子桌面，使用 ScreenDC 和 Seize，不能用 BindTarget 将其缩到单个窗口。当前[子桌面实现](https://github.com/MaaXYZ/MaaFramework/blob/v6.1.0-beta.2/source/MaaToolkit/Win32ChildSession/ChildDesktop.cpp#L63-L64)请求 1920×1080。项目的 720×1358 是游戏规范化坐标，不能直接套在桌面截图上。[官方测试](https://github.com/MaaXYZ/MaaFramework/blob/v6.1.0-beta.2/test/python/test_ipc_controller.py#L211-L246)可作为子桌面测试参考，仍需单独验证主桌面焦点、中文输入和业务回读。

## 验证顺序

下表是后续实验设计。本轮只完成资料、源代码、包内容和系统开关核查。开启系统功能、登录以及真实游戏操作均未执行。

| 顺序 | 最小实验 | 放行条件与失败处理 |
| --- | --- | --- |
| 1. 无游戏的隔离验证 | 在单独环境用普通测试窗模拟点击、拖动、主动激活、弹窗、延迟激活和销毁重建。用主桌面的本地测试编辑框验证连续输入。先核对可能自动启动的应用，防止子会话意外启动微信 | 两侧会话 ID 不同，主桌面测试框保持焦点，光标和剪贴板不受影响。故意制造的焦点异常能被检测。失败则先处理隔离层 |
| 2. 登录共存性 | 先在专用测试账号和环境中验证官方启动路径、应用实例和可写目录。仅在不影响日常账号且获得允许后验证真实场景 | 主微信不掉线、不弹登录请求。子会话单独拥有目标游戏，启动不会交还主会话。遇到可能踢出主登录的提示即不继续，不尝试绕过 |
| 3. 只读一致性 | 确认窗口所属会话、进程启动时间、包版本、账号、家族、期数、存储来源。读取两份新快照，对比任务实例、贡献和物品。验证游戏客户区帧会更新 | 数据读数与画面来自同一实例。只有一份数据目录、进程最多或窗口同名都不足以证明归属。识别不了就不发输入 |
| 4. 无消费导航 | 先在测试环境做手机、家族、狮王看板、返回、农场地图拖动和餐厅切页。每次都要取得页面变化证明 | 主微信所在会话没有游戏、脚本弹窗或意外焦点事件。子会话中仍仅用通过验证的后台窗口输入。若要求主动激活游戏才能执行，方案未通过 |
| 5. 业务和挂机 | 有明确实机范围后再做普通饲料、牛肉与餐厅的独立验收，加入断线、重启、长时间等待和中途停止 | 焦点、主桌面输入、动作进度、费用、奖励和断点同时通过。业务失败不能用“零抢焦点”抵消 |

如果第 2 步失败，先区分“同一 Windows 用户目录互斥”和“同一微信账号互斥”。只对前者评估独立 Windows 环境。没有保留主微信登录的受支持路径时，应明确报告兼容性限制，保留只读分析能力，不自动切回主桌面点击。

## 目标结构

**主桌面负责发任务和看回执，游戏所在会话负责全部游戏读写。** 保持每个动作只由一个工作进程执行。优先做最小实验，验证通过后再引入下列模块。

```mermaid
flowchart LR
    subgraph Parent["主会话"]
        A["微信聊天"]
        B["Electron 控制台"]
        C["会话管理 / 启停、健康检查、停止信号"]
        D["焦点记录 / 仅测试时"]
        B --> C
        D --> B
    end
    subgraph Child["隔离会话"]
        E["子会话工作进程 / 唯一写入者"]
        F["只读快照 / 版本、身份、任务和库存"]
        G["决策 / 本轮目标及预算"]
        H["先记意图 / 只发一次 / 读取结果"]
        I["Maa 客户区画面 / 目标窗口输入"]
        J["该会话内的游戏"]
        K["回执与下一检查时间"]
        E --> F
        F --> G
        G --> H
        H --> I
        I --> J
        J --> F
        H --> K
        K --> E
    end
    C -->|任务模板、冻结参数、停止| E
    K -->|进度与脱敏摘要| B
```

### 代码职责与迁移

以下路径均相对仓库根目录。新增项是设计建议。业务代码继续使用同一套任务规则。

| 模块 | 保留或新增的职责 | 禁止的依赖 |
| --- | --- | --- |
| `app/ui.js`、`tools/desktop_bridge.py`、`tools/hud_runtime.py` | 显示当前会话、已确认进度、下次检查、最后回执和停止按钮。只接收固定任务模板和参数 | 隔离模式下，首页读取、监控预览、启动预检都不能再从主会话查找游戏或读取本地账号 |
| `tools/session_host.py`（拟新增） | 独立进程加载实验版 Toolkit，管理子会话及其生命周期。用已验证的固定入口启动子工作进程，维持连接并转发停止信号 | 禁止在主桌面直接启动 Provider，禁止把任意命令行透传给执行器。不得把令牌、登录文件或原始截图写进界面日志 |
| `tools/session_worker.py`（拟新增）、`tools/ui_worker.py` | 子进程启动时先证明自身会话不同于控制台，再取得唯一执行权、校验版本、恢复回执。复用现有 Maa 执行器 | 没有确认子会话身份时，不允许绑定任意同名游戏。不可把主进程的 PID 直接当成子会话持锁证明 |
| `tools/game_session.py`（拟新增） | 一次绑定返回会话 ID、进程 ID 及创建时间、顶层与渲染窗句柄、本次绑定编号、客户区尺寸、缩放和裁剪。重建后旧帧与旧坐标全部失效 | 禁止根据标题、单一进程名或上次句柄自动追随新窗口 |
| `tools/decoded_runtime.py`、`tools/read_only_game_state.cjs`、`tools/read_only_memory.py` | 将同一绑定传到读取端。限定到已确认的会话、应用实例和存储来源，重连时丢弃旧进程提示和常驻读取器，重新证明身份 | 禁止按工作集最大者决定归属。保留现有只读范围，禁止向客户端写入或把主会话快照混进子会话 |
| `tools/maa_frame_normalize.py`、`tools/lion_task_ui.py` | 集中控制器创建、截图、几何映射、页面证据、点击、拖动和释放。先改狮王和共用导航，再收拢农田、磨坊、订单与独立诊断入口 | 禁用真实鼠标及原生激活式输入。截图偏移从模块全局变量迁到对应帧，不能把其他窗口的偏移用于当前动作 |
| `tools/run_lion_loop.py`、`tools/lion_loop_operation.py`、`tools/lion_wait.py` | 管理轮次、预算、等待、恢复和唯一业务账本。封装会话就绪检查，等待结束先重新读状态 | 业务层不读取主会话前台进程名。微信聊天活动不参与判断脚本是否能继续 |
| `tools/focus_trace.py`（拟新增） | 仅在验收时记录主会话前台、焦点变化与动作时间线，识别旧窗口和重建窗口 | 只观测，禁止抢回焦点、记录聊天内容、窗口标题、用户键入或剪贴板内容 |

**为什么保留工作进程。** 6.1 测试版只在会话管理进程中验证。首选用它维持隔离环境并启动固定工作进程。工作进程继续用独立的 5.13.1 环境，在子会话内部走已有限定窗口的截图和消息路径。两个环境分进程，不把两个版本的 DLL 加入同一搜索路径。Provider 自带的整桌面点击、键入、停止同名进程等能力不接入业务层。若子会话中的 FramePool、渲染或后台输入不可靠，保留失败结论，禁止降级到主桌面。

**控制与停止。** 把互斥权放到真正执行业务的进程。父子会话用限当前用户的本地通信通道交换运行编号、冻结配置摘要、操作编号、心跳和停止信号。现有 [workflow_lock](../tools/ui_worker.py) 依赖本地文件和进程亲缘关系，跨会话启动后需重新核验，不能让父子分别抢同一把锁。控制台只允许一个活跃运行编号，租约过期不得发新动作。Esc 和结束按钮保留，主会话负责转发紧急停止，不能只在子桌面监听。若按下期间断连，先释放本次按住的输入，留存未决意图，禁止接着发下一笔。

### 操作与恢复约定

1. **读状态**。新快照核对版本、本人、家族、期数、任务与订单实例、有效期。选择、库存和费用继续用直接读取。看板未加载时只能走有页面证据的导航，无法确认时不把空缓存当成空闲任务。
2. **做决策**。一次只产生一项动作。等待记录写入原因、到期时间及下次核对时间。到点后回到第一步，不能按时间直接发点击。
3. **留意图**。沿用原任务回执，带上运行编号、轮次、动作编号、目标实例、预期变化和当前会话绑定编号。支付、升级、交单、收取与领奖都先写意图。
4. **只发一次**。重新确认绑定、页面和目标控件。明确尚未投递可以撤回未发送的意图。消息已经发出、发送中断或响应丢失时，都只能先读结果。界面和会话管理层不能重试业务请求。
5. **验收与续跑**。核对库存、计划、订单状态、任务进度或贡献变化后记为成功。断线期间可能已成交，恢复先对账。若游戏重建，验证新实例仍在隔离会话、身份一致、旧意图已核清才可继续。需要重新认证时通知用户，主桌面不自动打开微信或确认登录。

## 业务链路

| 阶段 | 复用模块 | 进入下一步的证据 |
| --- | --- | --- |
| 启动与恢复 | `run_lion_loop`、`lion_loop_operation` | 原轮次、次数、预算和未决操作一致。本期目标 26，达到单次目标或授权上限即结束 |
| 候选 | `lion_acquisition`、`run_lion_acquisition` | 本人已接优先，其次本人已升级，再查可执行的空闲 UP。排除星级与他人预留。定向执行不转做其他 UP。复核指定员工上阵和预计时间 |
| 备料与接取 | `lion_fields`、`lion_supply`、`lion_orders` | 先核对整批普通饲料或可用订单与库存。接取前重新读同一槽位。狮王礼券刷新、升级、餐厅免费换单分别记账，沿用原限额 |
| 牛肉 | `lion_ranch`、`lion_supply`、`run_lion_task` | 普通饲料不足就核对磨坊，原料不足再安排员工种玉米、甘蔗、土豆。每批投放、喂养、自然成熟、收获均核对实际状态，按个人任务进度推进 |
| 餐厅 | `lion_orders`、`order_board_helpers` | 聚会和外卖共用番茄、小麦库存。缺目标配方才免费更换。按订单实例跟踪提交、扣料、配送、领奖和 UP 进度，防止重复交单 |
| 结算 | `run_lion_task.claim`、`run_lion_loop.local_counter` | 任务终态、奖励增量、次数消耗、返回页面和两次本地贡献读数一致。核对完成数加一和积分增量后才能进入下一轮 |

生产和配送的自然等待、用户主动停止、身份不明与结果未确认各有独立状态。普通饲料和磨坊之外的加速道具、珍珠、付费购买不进入本次方案。农田复原保留独立入口，只处理明确授权的计划。

## 验收矩阵

以下数值为建议测试量，尚未执行。每轮同时记录前台质量和有证据的任务吞吐量，缺一项就不能通过。

| 项目 | 场景与样本 | 合格条件 |
| --- | --- | --- |
| 记录器自检 | 在专用测试环境制造一次很短的切换后立即复原，再销毁并重建测试窗 | 两个事件都捕获，不能把首尾句柄相同判为通过 |
| 分段对照 | 无工作进程、仅界面轮询、仅读本地数据、仅绑定截帧、仅窗口保护、单击、连续拖动、延迟弹窗、重建逐段对比 | 分开记录输入前、按下、释放、恢复样式、延迟响应。能区分“用户打开微信后无输入也跳转”和“收到游戏动作后跳转” |
| 聊天并发 | 先用本地测试编辑框和仿真窗。获准后再由真人自然使用微信，覆盖中文组合输入、切换聊天、粘贴、滚动和打开独立聊天窗。至少 100 次切换、300 次点击、60 次拖动 | 主桌面意外切入游戏、脚本主动置前、用户输入中断、鼠标被移动、聊天窗口被遮挡均为 0。测试不向任何联系人发消息 |
| 有效运行 | 让微信一直在主桌面前台，安排至少 3 个到期动作。与普通编辑器前台场景使用相同任务 | 到期动作都有执行回执，因聊天延后的次数为 0。记录到期到派发延迟、最大值、失败原因和实际进度。没有动作的时段不能充当成功样本 |
| 故障恢复 | 模拟断线、超时重登、窗口换代、同名窗口、冷缓存、错误账号、过期帧、发送后丢失回执、Esc 及父进程退出 | 主桌面自动启动游戏 0 次，错误实例输入 0 次，重复扣费、交单、领奖 0 次。断点恢复不清空累计用量 |
| 长时间运行 | 先做 2 小时混合负载，再做 8 小时隔离环境测试。实机仅执行另行明确的范围。分别测试控制台最小化、子会话显示状态、游戏最小化和主机休眠恢复 | 分项列出通过与失败。控制台能收起不等于游戏可以最小化。休眠期间不承诺运行，唤醒后先重新确认状态 |

**推荐测量方法。** 主会话独立观测器通过 [SetWinEventHook](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-setwineventhook) 的进程外模式分别订阅前台变化、焦点变化及必要的窗口显示事件。保留消息循环，回调仅入队，记录事件时间、动作编号和匿名窗口类别。配合 [GetGUIThreadInfo](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-getguithreadinfo) 核对活动窗口与输入焦点，另查遮挡和层级变化。窗口切换期间读数无效时标为未知。记录器不接管输入，不看聊天文字，不用首尾截图代替事件流。

**发布标准。** 离线回放、隔离测试窗、实机只读、实机导航、实际业务和长测分别报告。未通过登录共存性时，不开展真实点击。未通过并发和故障测试时，界面不能宣称“微信聊天与挂机互不影响”。若只有主桌面隔离通过，游戏最小化继续标为未验证。

## 调研索引

- **可复核的一手依据**　微软 API 契约、Maa 对应版本的源码和发行包、项目当前工作树及脱敏历史事件。来源链接见各段。官方 Win32 文档说明操作系统行为，不能替代具体游戏的兼容性测试。
- **待验证线索**　上游 Chromium 的鼠标处理与激活逻辑。微信定制宿主、同账号双会话、FramePool 在子会话中的表现，以及长期运行效果均需单独验证。
- **检索用词**　`MaaFramework Windows 子会话 Provider`、`Win32 MessageInput send_activate`、`AnchoredTouch ensure_hittable`、`FramePoolWithPseudoMinimize`、`Chrome_RenderWidgetHostHWND OnMouseRange`、`HWNDMessageHandler Activate`、`Windows Child Sessions single instance`、`微信小游戏 PC 独立登录 同一账号`、`微信小游戏 PostMessage 抢焦点`。
- **本轮证据范围**　没有新增游戏截图、在线账号读取、输入实验、桌面切换、系统功能变更或软件安装。项目保留本文，不保存下载包或额外的隐私诊断文件。
