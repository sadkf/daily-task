import SwiftUI
import AppKit

struct Entry: Decodable, Identifiable {
    let id, parent, days: Int
    let title, status, label, detail, since: String
    let project, today, scheduled: Bool
    let rule, stats, summary, alarm: String
    let week: [String]
    var habit: Bool { !rule.isEmpty }
    var canTick: Bool { !done && (!habit || scheduled) && (!(habit || project) || !today) }
    var tickTitle: String { habit ? (today ? "已打卡" : "今日打卡") : project ? (today ? "今天已推进" : "今日打卡") : "完成" }
    var caption: String { habit ? detail : label + (project ? " · 长期" : "") + (today ? " · 今日已推进" : "") + (alarm.isEmpty || done ? "" : " · ⏰ " + alarm) }
    let history: [String]
    var done: Bool { status == "done" }
    var color: Color {
        switch status {
        case "blocked": return .orange
        case "sleep": return .indigo
        case "running": return .blue
        case "done": return .secondary
        default: return .teal
        }
    }
}
struct Reply: Decodable { let items: [Entry]?; let error: String? }

// The application and the CLI use the same Python engine and advisory lock.
func request(_ data: Data) throws -> Reply {
    let resources = Bundle.main.resourceURL!
    let job = Process(), input = Pipe(), output = Pipe()
    let python = try String(contentsOf: resources.appendingPathComponent("python-path"), encoding: .utf8)
    job.executableURL = URL(fileURLWithPath: python)
    job.arguments = ["-B", "-E", "-s", resources.appendingPathComponent("bridge.py").path]
    job.standardInput = input; job.standardOutput = output
    try job.run()
    try input.fileHandleForWriting.write(contentsOf: data)
    try input.fileHandleForWriting.close()
    let result = output.fileHandleForReading.readDataToEndOfFile()
    job.waitUntilExit()
    return try JSONDecoder().decode(Reply.self, from: result)
}

enum Operation: String, Identifiable {
    case add = "新建任务", child = "添加子任务", progress = "记录推进", edit = "修改标题"
    case alarm = "任务闹铃"
    case schedule = "打卡规则", stop = "结束打卡"
    case block = "等待外部条件", sleep = "休眠", wait = "等待其他任务", finish = "结束长期任务"
    var id: String { rawValue }
}

@MainActor final class Model: ObservableObject {
    @Published var entries: [Entry] = []
    @Published var selected: Int?
    @Published var search = ""
    @Published var filter = 0
    @Published var operation: Operation?
    @Published var error = ""
    @Published var busy = false
    var current: Entry? { visible.first { $0.id == selected } }
    func children(_ id: Int) -> [Entry] { entries.filter { $0.parent == id } }
    var visible: [Entry] {
        let today = entries.filter { $0.habit && $0.scheduled && !$0.done }
        let ordered = entries.filter { $0.parent == 0 }.flatMap { [$0] + children($0.id) }
        return (filter == 4 ? today + ordered.filter { !$0.scheduled } : ordered).filter { entry in
            guard search.isEmpty || entry.title.localizedCaseInsensitiveContains(search) else { return false }
            switch filter {
            case 1: return !entry.done && (entry.project || entry.parent != 0)
            case 2: return ["blocked", "sleep"].contains(entry.status)
            case 3: return entry.done
            case 4: return !entry.done && entry.habit
            default: return !entry.done
            }
        }
    }
    func focus() { if current == nil { selected = visible.first?.id } }
    func send(_ command: [String:Any] = [:]) {
        guard !busy, let data = try? JSONSerialization.data(withJSONObject: command) else { return }
        busy = true; error = ""
        let previous = Set(entries.map(\.id))
        Task {
            defer { busy = false }
            do {
                let reply = try await Task.detached { try request(data) }.value
                if let problem = reply.error { error = problem; return }
                entries = reply.items ?? []
                operation = nil
                if command["add"] != nil {
                    search = ""; filter = 0
                    selected = entries.first { !previous.contains($0.id) }?.id
                    if selected == nil { error = "已有同名任务，没有重复添加。" }
                }
                focus()
            } catch { self.error = "同步失败：\(error.localizedDescription)" }
        }
    }
    func act(_ action: String, _ t: Entry) { send(["action":action, "number":t.id]) }
    func tick(_ t: Entry) {
        guard t.canTick else { return }
        if t.project { act("progress", t) } else { send(["complete":[t.id]]) }
    }
    func present(_ op: Operation) { error = ""; operation = op }
}

struct Editor: View {
    @ObservedObject var model: Model
    let op: Operation
    let target: Entry?
    @State private var text = ""
    @State private var kind = 0
    @State private var weekdays = Set(1...7)
    var rule: String { weekdays.sorted().map { String($0) }.joined() }
    var repetition: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("重复").font(.headline)
                Spacer()
                Button("每天") { weekdays = Set(1...7) }
                Button("工作日") { weekdays = Set(1...5) }
                Button("一三五") { weekdays = [1,3,5] }
            }
            HStack(spacing:8) {
                ForEach(1...7,id:\.self) { i in
                    Button { weekdays.formSymmetricDifference([i]) } label: {
                        Text(String(Array("一二三四五六日")[i-1])).frame(maxWidth:.infinity,minHeight:34)
                            .background(weekdays.contains(i) ? Color.teal : Color.secondary.opacity(0.12),in:RoundedRectangle(cornerRadius:9))
                            .foregroundStyle(weekdays.contains(i) ? Color.white : Color.primary)
                    }.buttonStyle(.plain)
                }
            }
            Text("点选星期，可多选。只在选定日期出现，漏打不累积。").font(.caption).foregroundStyle(.secondary)
        }
    }
    @State private var enabled = false
    @State private var alarmDate = Calendar.current.date(bySettingHour:9,minute:0,second:0,of:Date()) ?? Date()
    var alarmTime: String {
        let parts = Calendar.current.dateComponents([.hour,.minute],from:alarmDate)
        return String(format:"%02d:%02d",parts.hour ?? 9,parts.minute ?? 0)
    }
    @State private var date = "明天"
    @State private var custom = ""
    @State private var deps = Set<Int>()
    @FocusState private var typing: Bool
    var day: String { date == "自定义" ? custom : date }
    func submit() {
        let n = target?.id ?? 0
        switch op {
        case .alarm: model.send(["action":"alarm", "number":n, "value":enabled ? alarmTime : "off"])
        case .add: model.send(["add":text, "long_term":kind == 1,"repeat":kind == 2 ? rule : "", "alarm":enabled ? alarmTime : ""])
        case .child: model.send(["add":text, "parent":n,"repeat":kind == 2 ? rule : "", "alarm":enabled ? alarmTime : ""])
        case .schedule: model.send(["action":"repeat", "number":n, "value":rule])
        case .stop: model.send(["action":"stop", "number":n])
        case .progress: model.send(["action":"progress", "number":n, "value":text])
        case .edit: model.send(["action":"edit", "number":n, "value":text])
        case .block: model.send(["action":"block", "number":n, "value":text, "check":day])
        case .sleep: model.send(["action":"sleep", "number":n, "value":day])
        case .wait: model.send(["action":"wait", "number":n, "deps":Array(deps)])
        case .finish: model.send(["complete":[n]])
        }
    }
    var body: some View {
        VStack(alignment:.leading, spacing:18) {
            Text(op.rawValue).font(.title2.bold())
            if op != .add, let t = target { Text(t.title).foregroundStyle(.secondary).lineLimit(3) }
            if op == .add || op == .child {
                Picker("类型", selection:$kind) {
                    Text("一次性").tag(0)
                    if op == .add { Text("长期").tag(1) }
                    Text("周期打卡").tag(2)
                }.pickerStyle(.segmented)
            }
            if op == .schedule || kind == 2 { repetition }
            if [.add,.child,.progress,.block,.edit].contains(op) {
                TextField(op == .block ? "等待原因" : op == .progress ? "今天做了什么？可留空打卡" : "任务标题", text:$text)
                    .textFieldStyle(.roundedBorder).controlSize(.large).focused($typing)
            }
            if [.alarm,.add,.child].contains(op) {
                HStack {
                    Toggle("闹铃", isOn:$enabled).toggleStyle(.switch)
                    Spacer()
                    DatePicker("提醒时间",selection:$alarmDate,displayedComponents:.hourAndMinute).labelsHidden().disabled(!enabled)
                }
                if enabled { Text("仅在可执行的日子响铃。今天已经完成或打卡则跳过。").font(.caption).foregroundStyle(.secondary) }
            }
            if op == .sleep || op == .block {
                Picker(op == .sleep ? "唤醒时间" : "跟进提醒", selection:$date) {
                    if op == .block { Text("不提醒").tag("") }
                    ForEach(["明天","后天","3天","下周一","7天","自定义"], id:\.self) { Text($0).tag($0) }
                }
                if date == "自定义" { TextField("YYYY-MM-DD", text:$custom) }
            }
            if op == .wait {
                Text("选中的任务全部完成后自动唤醒").font(.callout)
                List(model.entries.filter { !$0.done && !$0.habit && $0.id != target?.id && $0.parent != target?.id && $0.id != target?.parent }) { item in
                    Toggle(item.title, isOn:Binding(get:{ deps.contains(item.id) },set:{ on in
                        if on { deps.insert(item.id) } else { deps.remove(item.id) }
                    }))
                }.frame(height:180)
            }
            if op == .finish { Text("结束后不再写入 Daily，下属打卡也将结束。只想打卡请返回。") }
            if op == .stop { Text("不再安排以后的打卡，保留之前的打卡记录。") }
            if !model.error.isEmpty { Text(model.error).foregroundStyle(.red) }
            HStack {
                Spacer()
                Button("取消") { model.operation = nil; model.error = "" }.keyboardShortcut(.cancelAction)
                Button(op == .finish || op == .stop ? "确认结束" : "保存", action:submit).keyboardShortcut(.defaultAction)
                    .disabled(model.busy || (op == .wait && deps.isEmpty) || ((kind == 2 || op == .schedule) && weekdays.isEmpty))
            }
        }.padding(26).frame(width:430).interactiveDismissDisabled(model.busy)
        .onAppear {
            typing = true
            if op == .alarm {
                enabled = true
                let parts = (target?.alarm ?? "").split(separator:":").compactMap { Int($0) }
                if parts.count == 2 { alarmDate = Calendar.current.date(bySettingHour:parts[0],minute:parts[1],second:0,of:Date()) ?? alarmDate }
            }
            if op == .edit { text = target?.title ?? "" }
            if op == .block { date = "" }
            if op == .schedule, let t = target, t.habit { weekdays = Set(t.rule.compactMap(\.wholeNumberValue)) }
        }
    }
}

struct Detail: View {
    @ObservedObject var m: Model
    let t: Entry
    var body: some View {
        ScrollView {
            VStack(alignment:.leading,spacing:18) {
                HStack {
                    Label(t.label,systemImage:"circle.fill").font(.caption.bold()).foregroundStyle(t.color)
                    Text(t.habit ? "周期打卡" : t.project ? "长期 · 累计推进 \(t.days) 天" : "短期").foregroundStyle(.secondary)
                    Spacer()
                    if !t.done {
                        Button { m.present(.alarm) } label: { Image(systemName:t.alarm.isEmpty ? "bell" : "bell.fill") }
                            .buttonStyle(.borderless).help("设置闹铃  ⌘T")
                    }
                    Text("#\(t.id)").monospacedDigit().foregroundStyle(.tertiary)
                }
                Text(t.title).font(.system(size:24,weight:.semibold)).textSelection(.enabled)
                if !t.detail.isEmpty { Text(t.detail).foregroundStyle(t.color) }
                if let parent = m.entries.first(where:{$0.id == t.parent}) { Text("所属 · " + parent.title).foregroundStyle(.secondary) }
                if !t.done { controls }
                if t.project { children }
                if t.habit {
                    Text(t.stats).bold()
                    HStack {
                        ForEach(t.week,id:\.self) { mark in
                            VStack { Text("周" + mark.prefix(1)).font(.caption); Text(mark.suffix(1)).font(.title2) }
                                .frame(maxWidth:.infinity).padding(.vertical,8)
                                .background(Color.teal.opacity(mark.hasSuffix("✓") ? 0.2 : 0.05),in:RoundedRectangle(cornerRadius:9))
                        }
                    }
                    Text("最近七天 · ✓ 已打卡   ○ 未打卡   · 无安排").font(.caption).foregroundStyle(.secondary)
                }
                Divider()
                Text("动态").font(.headline)
                ForEach(Array(t.history.enumerated()),id:\.offset) { _, note in
                    Text(note).font(.callout).foregroundStyle(.secondary).textSelection(.enabled)
                }
            }.padding(26).frame(maxWidth:.infinity,alignment:.leading)
        }.id(t.id)
    }
    var controls: some View {
        HStack {
            Button { m.tick(t) } label: {
                Label(t.tickTitle,systemImage:"checkmark.circle")
            }.buttonStyle(.borderedProminent).disabled(!t.canTick)
            if t.project || t.habit { Button("记录推进") { m.present(.progress) }.disabled(t.habit && !t.scheduled) }
            Button(t.status == "ready" ? "开始" : "回到待办") { m.act(t.status == "ready" ? "start" : "wake",t) }
            Menu("更多") {
                Button("设置闹铃…") { m.present(.alarm) }
                Button("修改标题") { m.present(.edit) }
                Button("阻塞与跟进") { m.present(.block) }
                Button("休眠") { m.present(.sleep) }
                Button("设置依赖") { m.present(.wait) }
                Divider()
                if t.project {
                    if m.children(t.id).isEmpty { Button("转成短期") { m.act("short",t) } }
                    Button("结束长期任务…") { m.present(.finish) }
                } else {
                    Button(t.habit ? "修改重复规则" : "转为周期打卡") { m.present(.schedule) }
                    if t.habit { Button("结束打卡…") { m.present(.stop) } }
                    else if t.parent == 0 { Button("转成长期") { m.act("long",t) } }
                }
            }.fixedSize()
        }
    }
    var children: some View {
        let all = m.children(t.id), todos = all.filter { !$0.habit }
        let count = todos.filter(\.done).count
        return VStack(alignment:.leading,spacing:12) {
            HStack { Text(t.summary.isEmpty ? "子任务" : t.summary).bold(); Spacer()
                if !t.done { Button("＋ 添加") { m.present(.child) }.buttonStyle(.borderless) } }
            if !todos.isEmpty { ProgressView(value:Double(count),total:Double(todos.count)) }
            ForEach(all) { child in
                HStack {
                    Button { m.tick(child) } label: { Image(systemName:child.done || child.today ? "checkmark.circle.fill" : "circle") }.buttonStyle(.plain).disabled(!child.canTick)
                    Text(child.title).strikethrough(child.done); Spacer(); Text(child.caption).font(.caption).foregroundStyle(child.color)
                }
            }
        }.padding(14).background(.quaternary.opacity(0.5),in:RoundedRectangle(cornerRadius:12))
    }
}

struct Dashboard: View {
    @ObservedObject var m: Model
    @FocusState private var searching: Bool
    var body: some View {
        HSplitView {
            VStack(alignment:.leading,spacing:12) {
                HStack { Text("我的任务").font(.title2.bold()); Spacer(); Text("\(m.visible.count)").foregroundStyle(.secondary) }
                TextField("搜索任务   ⌘F",text:$m.search).textFieldStyle(.roundedBorder).focused($searching)
                Picker("筛选",selection:$m.filter) {
                    Text("未完").tag(0); Text("长期").tag(1); Text("打卡").tag(4); Text("等待").tag(2); Text("完成").tag(3)
                }.labelsHidden().pickerStyle(.segmented)
                List(m.visible,selection:$m.selected) { item in
                    HStack(spacing:10) {
                        Image(systemName:item.done || item.today ? "checkmark.circle.fill" : item.project ? "square.stack.3d.up.fill" : item.parent != 0 ? "arrow.turn.down.right" : "circle").foregroundStyle(item.color)
                        VStack(alignment:.leading,spacing:5) {
                            Text(item.title).font(.body.weight(.medium)).lineLimit(2)
                            Text(item.caption).font(.caption).foregroundStyle(.secondary)
                        }
                    }.padding(.vertical,5).tag(item.id)
                }.listStyle(.sidebar).scrollContentBackground(.hidden)
                Button { m.present(.add) } label: { Label("新建任务   ⌘N",systemImage:"plus.circle.fill").frame(maxWidth:.infinity) }.controlSize(.large).buttonStyle(.borderedProminent)
            }.padding(16).frame(minWidth:285,idealWidth:315,maxWidth:420).background(.thinMaterial)
            VStack {
                if let entry = m.current { Detail(m:m,t:entry) }
                else { Spacer(); Image(systemName:"checkmark.seal").font(.largeTitle).foregroundStyle(.teal); Text("这里暂时没有任务").foregroundStyle(.secondary); Spacer() }
                if !m.error.isEmpty { Text(m.error).foregroundStyle(.red).padding() }
            }.frame(minWidth:430,maxWidth:.infinity,maxHeight:.infinity)
        }.frame(minHeight:480).tint(.teal).disabled(m.busy)
        .toolbar {
            Button { searching = true } label: { Image(systemName:"magnifyingglass") }.keyboardShortcut("f").help("搜索  ⌘F")
            Button { m.send() } label: { Image(systemName:"arrow.clockwise") }.keyboardShortcut("r").help("同步 Daily  ⌘R")
        }
        .onChange(of:m.search) { m.focus() }.onChange(of:m.filter) { m.focus() }
        .onAppear { m.send(); NSApp.activate(ignoringOtherApps:true) }
        .onReceive(NotificationCenter.default.publisher(for:NSApplication.didBecomeActiveNotification)) { _ in if m.operation == nil { m.send() } }
        .onReceive(NotificationCenter.default.publisher(for:.NSCalendarDayChanged)) { _ in if m.operation == nil { m.send() } }
        .sheet(item:$m.operation) { op in Editor(model:m,op:op,target:m.current) }
    }
}

@main struct DailyTaskApp: App {
    @StateObject var m = Model()
    var body: some Scene {
        Window("Daily Task", id:"tasks") { Dashboard(m:m) }.defaultSize(width:900,height:590)
        .commands {
            CommandGroup(replacing:.newItem) {
                Button("新建任务") { m.present(.add) }.keyboardShortcut("n").disabled(m.busy || m.operation != nil)
            }
            CommandMenu("任务") {
                Group {
                    Button("完成 / 今日打卡") { if let t = m.current { m.tick(t) } }.keyboardShortcut(.return,modifiers:.command)
                    Button("设置闹铃") { m.present(.alarm) }.keyboardShortcut("t")
                    Button("改名") { m.present(.edit) }.keyboardShortcut("e")
                    Button("阻塞") { m.present(.block) }.keyboardShortcut("b")
                    Button("休眠") { m.present(.sleep) }.keyboardShortcut("z",modifiers:[.command,.option])
                    Button("唤醒") { if let t = m.current { m.act("wake",t) } }.keyboardShortcut("w",modifiers:[.command,.shift])
                    Button("记录推进") { m.present(.progress) }.keyboardShortcut("l").disabled(m.current?.project != true && m.current?.habit != true)
                    Button("添加子任务") { m.present(.child) }.keyboardShortcut("n",modifiers:[.command,.shift]).disabled(m.current?.project != true)
                }.disabled(m.current?.done != false || m.busy || m.operation != nil)
            }
        }
    }
}
