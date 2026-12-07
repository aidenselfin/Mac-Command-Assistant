import AppKit
import SwiftUI

struct ChatMessage: Identifiable {
    let id = UUID()
    let role: String
    let text: String
}

struct Approval: Decodable {
    let approval_id: String
    let operation: String
    let target: String
    let targets: [String]
    let previews: [String]?  // delete: head lines or binary kind·size per target, in order
    let preview: String
    let truncated: Bool
    let characters: Int
}

@MainActor
final class Backend: ObservableObject {
    static let shared = Backend()
    @Published var messages: [ChatMessage] = []
    @Published var state = "STARTING"
    @Published var tool = ""
    @Published var folders: [String] = []
    @Published var choices: [String] = [] { didSet { syncChips() } }
    @Published var approval: Approval? { didSet { syncChips() } }
    @Published var attachment: String?
    // Files the command made, edited or was asked for (at most 5), each a chip the user drags out;
    // with the chat window closed they also float over other apps.
    @Published var dragFiles: [URL] = [] { didSet { if dragFiles.isEmpty { FileBox.shared.show([]) } } }
    @Published var online = false
    @Published var pending = false { didSet { if !pending { Toast.shared.thinking(nil) } } }
    @Published var transcribing = false
    private var process: Process?
    private var input: FileHandle?
    private var buffer = Data()
    private var reveal = false
    private var voiceClip: URL?
    private var voiceCancelled = false
    private var session = UUID()
    /// Idle this long, the backend and its Node helper (~160MB) stop; the next use starts them.
    private static let sleepAfter: Duration = .seconds(3600)
    private var sleepTimer: Task<Void, Never>?
    private var asleep = false
    private var wakeRequested = false
    private var userCancelled = false
    private var shuttingDown = false
    private var terminating = false
    private var reattachOnWake: String?
    private var observing = false
    /// Work that arrived while the backend was asleep or starting; runs once it reports a state.
    private var whenOnline: [() -> Void] = []

    var running: Bool { process != nil }

    // canBecomeMain: the menu-bar item's own window is visible but is not the chat
    private var chatShown: Bool {
        NSApp.isActive && NSApp.windows.contains { $0.isVisible && $0.canBecomeMain && !($0 is NSPanel) }
    }

    /// With the chat window closed or behind another app, a pending choice or approval becomes chips.
    fileprivate func syncChips() {
        guard !chatShown, !pending, state != "STOPPED" else { ChoiceChips.shared.hide(); return }
        if let approval {
            let first = approval.targets.first.map { ($0 as NSString).lastPathComponent } ?? approval.target
            let more = approval.targets.count > 1 ? " 외 \(approval.targets.count - 1)개" : ""
            let to = ["move", "copy"].contains(approval.operation)
                ? " → " + (approval.target as NSString).lastPathComponent : ""
            let target = first + more + to
            Toast.shared.dismiss()
            ChoiceChips.shared.show("\(approvalTitle(approval.operation)) · \(target)", [
                ("승인", { [weak self] in self?.decide(true) }),
                ("취소", { [weak self] in self?.decide(false) }),
            ])
        } else if !choices.isEmpty {
            let question = messages.last(where: { $0.role == "assistant" })?.text ?? "골라 주세요"
            Toast.shared.dismiss()
            ChoiceChips.shared.show(question, choices.enumerated().map { index, label in
                (label, { [weak self] in self?.submit("\(index + 1)번") })
            })
        } else { ChoiceChips.shared.hide() }
    }

    private func approvalTitle(_ operation: String) -> String {
        switch operation {
        case "delete": "파일 삭제"
        case "move": "파일 이동"
        case "copy": "파일 복사"
        case "mkdir": "폴더 생성"
        case "convert": "파일 변환"
        default: "파일 변경"
        }
    }

    var canSubmit: Bool {
        online && !pending && ["IDLE", "WAITING_USER_INPUT"].contains(state)
    }
    var idle: Bool { online && !pending && state == "IDLE" }

    func start() {
        guard process == nil else { return }
        let wasAsleep = asleep
        asleep = false
        wakeRequested = false
        userCancelled = false
        shuttingDown = false
        if !wasAsleep {
            attachment = nil
            reattachOnWake = nil
        } else if let saved = reattachOnWake ?? attachment {
            reattachOnWake = nil
            var info = stat()
            if lstat(saved, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG {
                // Run reattach BEFORE any queued submit/voice action that triggered the wake.
                whenOnline.insert({ [weak self] in self?.attachFile(saved) }, at: 0)
            } else {
                attachment = nil
                append("notice", "대기 중 첨부 파일이 이동되거나 삭제되어 첨부를 해제했습니다.")
            }
        }
        if !observing {
            observing = true
            // Showing the chips depends on whether the chat window is up, which changes without any event.
            for name in [NSApplication.didResignActiveNotification, NSApplication.didBecomeActiveNotification,
                         NSWindow.willCloseNotification] {
                NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { _ in
                    DispatchQueue.main.async { Task { @MainActor in Backend.shared.syncChips() } }
                }
            }
            // Coming back to the chat window wakes the backend before the user starts typing.
            NotificationCenter.default.addObserver(
                forName: NSApplication.didBecomeActiveNotification, object: nil, queue: .main) { _ in
                Task { @MainActor in Backend.shared.wake() }
            }
        }
        // app_tree: the native-preview code this app was built from, so the backend can warn when stale.
        // backend: the symbio-bridge executable. args: only a UI test replaces the real backend with a scripted one.
        struct Runtime: Decodable { let project: String; let backend: String; let app_tree: String?; let args: [String]? }
        do {
            guard let url = UITest.runtime ?? Bundle.main.url(forResource: "runtime", withExtension: "json") else {
                throw CocoaError(.fileNoSuchFile)
            }
            let runtime = try JSONDecoder().decode(Runtime.self, from: Data(contentsOf: url))
            let child = Process()
            let stdin = Pipe(), stdout = Pipe()
            session = UUID()
            let current = session
            buffer = Data()
            state = "STARTING"
            online = false
            pending = false
            approval = nil
            choices = []
            child.executableURL = URL(fileURLWithPath: runtime.backend)
            child.arguments = runtime.args ?? []
            child.currentDirectoryURL = URL(fileURLWithPath: runtime.project)
            var environment = ProcessInfo.processInfo.environment
            environment["SYMBIO_APP_TREE"] = runtime.app_tree
            // 앱 아이콘으로 켜면 PATH가 최소라 filesystem MCP가 쓰는 node를 못 찾는다.
            let extra = "/opt/homebrew/bin:/usr/local/bin"
            environment["PATH"] = extra + ":" + (environment["PATH"] ?? "/usr/bin:/bin")
            child.environment = environment
            child.standardInput = stdin
            child.standardOutput = stdout
            child.standardError = FileHandle.nullDevice
            let (stream, continuation) = AsyncStream<Data>.makeStream()
            stdout.fileHandleForReading.readabilityHandler = { handle in
                let data = handle.availableData
                if data.isEmpty {
                    handle.readabilityHandler = nil
                    continuation.finish()
                } else {
                    continuation.yield(data)
                }
            }
            Task { @MainActor [weak self] in
                for await data in stream {
                    guard let self, self.session == current else { break }
                    self.consume(data)
                }
            }
            child.terminationHandler = { [weak self] _ in
                Task { @MainActor in
                    guard let self, self.session == current else { return }
                    self.process = nil
                    self.input = nil
                    self.online = false
                    self.pending = false
                    self.transcribing = false
                    self.approval = nil
                    self.choices = []
                    self.state = self.asleep ? "SLEEPING" : "STOPPED"
                    // Restart if a wake, queued action, or active cancel requested it (never during app termination).
                    let shouldRestart = !self.terminating
                        && (!self.whenOnline.isEmpty || self.wakeRequested || self.userCancelled)
                    self.userCancelled = false
                    self.wakeRequested = false
                    self.shuttingDown = false
                    if shouldRestart {
                        self.start()
                    } else if !self.asleep {
                        self.attachment = nil
                        self.whenOnline = []
                    }
                }
            }
            try child.run()
            process = child
            input = stdin.fileHandleForWriting
        } catch {
            state = "STOPPED"
            shuttingDown = false
            wakeRequested = false
            whenOnline = []
            append("error", "백엔드를 시작하지 못했습니다. run.sh로 다시 실행해 백엔드(symbio-bridge)를 빌드하세요.")
        }
    }

    private func consume(_ data: Data) {
        buffer.append(data)
        while let newline = buffer.firstIndex(of: 10) {
            let line = Data(buffer[..<newline])
            buffer.removeSubrange(...newline)
            guard let value = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
                  let type = value["type"] as? String else { continue }
            let text = value["text"] as? String ?? ""
            switch type {
            case "config":
                folders = value["folders"] as? [String] ?? []
                reveal = value["finder_reveal"] as? Bool ?? false
            case "state":
                guard input != nil, !shuttingDown else { break }
                state = value["state"] as? String ?? "STARTING"
                online = true
                wakeRequested = false
                if state == "IDLE", !userCancelled {
                    if resetWhenIdle { pending = false; newConversation() }
                }
                if canSubmit {
                    let queued = whenOnline
                    whenOnline = []
                    queued.forEach { $0() }
                }
                scheduleSleep()
            case "tool": tool = value["name"] as? String ?? ""
            case "approval":
                pending = false
                userCancelled = false
                if let decoded = try? JSONDecoder().decode(Approval.self, from: line) {
                    approval = decoded
                } else {
                    append("error", "승인 정보를 읽지 못해 요청을 취소했습니다.")
                    _ = send("cancel")
                }
            case "clarification":
                pending = false
                userCancelled = false
                append("assistant", text)
                choices = value["choices"] as? [String] ?? []
            case "completed", "error":
                pending = false
                userCancelled = false
                approval = nil
                choices = []
                tool = ""
                append(type == "error" ? "error" : "assistant", text)
                if type == "completed" {
                    dragFiles = (value["offer_paths"] as? [String] ?? []).compactMap(offerable)
                    // canBecomeMain: the menu-bar item's own window is visible but is not the chat
                    if !dragFiles.isEmpty, !chatShown || value["show_box"] as? Bool == true { FileBox.shared.show(dragFiles) }
                }
                if type == "completed", reveal,
                   let paths = value["changed_paths"] as? [String], !paths.isEmpty {
                    let checked = paths.compactMap(offerable)
                    if !checked.isEmpty { NSWorkspace.shared.activateFileViewerSelecting(checked) }
                }
                if resetWhenIdle, state == "IDLE", !pending, !userCancelled { newConversation() }
            case "attachment":
                if let path = value["path"] as? String { attachment = path }
                else if text.isEmpty { attachment = nil }
                if !text.isEmpty { append("error", text) }
            case "rejected":
                pending = false
                transcribing = false
                userCancelled = false
                if let clip = voiceClip { try? FileManager.default.removeItem(at: clip) }
                voiceClip = nil
                append("error", text)
            case "transcript":
                pending = false
                transcribing = false
                voiceClip = nil
                let cancelled = voiceCancelled
                voiceCancelled = false
                if cancelled {
                    if resetWhenIdle, state == "IDLE", !pending, !userCancelled { newConversation() }
                    break
                }
                if let problem = value["error"] as? String {
                    append("error", problem)
                } else if text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    Toast.shared.show("notice", "음성을 알아듣지 못했어요. 다시 말씀해 주세요.")
                } else {
                    submit(text)
                }
                if resetWhenIdle, state == "IDLE", !pending, !userCancelled { newConversation() }
            case "notice": append("notice", text)
            case "_test" where UITest.active: UITest.handle(value)
            case "stopped":
                input = nil
                online = false
                pending = false
                approval = nil
                choices = []
                tool = ""
                state = asleep ? "SLEEPING" : "STOPPED"
            default: break
            }
        }
    }

    /// A regular file inside an allowed folder, not reached through a symlink; anything else is never offered.
    private func offerable(_ path: String) -> URL? {
        guard !path.isEmpty, path.hasPrefix("/") else { return nil }
        let standardized = URL(fileURLWithPath: path).standardizedFileURL.path
        var linkInfo = stat()
        guard lstat(standardized, &linkInfo) == 0, (linkInfo.st_mode & S_IFMT) == S_IFREG else { return nil }
        guard let resolvedPtr = realpath(standardized, nil) else { return nil }
        defer { free(resolvedPtr) }
        let resolved = String(cString: resolvedPtr)
        // String comparison matches Unicode NFC/NFD canonically while still rejecting symlinks.
        guard standardized == resolved else { return nil }
        let allowed = folders.contains { raw in
            let root: String
            if let ptr = realpath(raw, nil) {
                defer { free(ptr) }
                root = String(cString: ptr)
            } else {
                root = URL(fileURLWithPath: raw).standardizedFileURL.path
            }
            let prefix = root == "/" ? "/" : (root.hasSuffix("/") ? root : root + "/")
            return resolved.hasPrefix(prefix)
        }
        guard allowed else { return nil }
        return URL(fileURLWithPath: resolved)
    }

    func removeDragFile(_ file: URL) {
        let target = file.standardizedFileURL.path
        dragFiles.removeAll { $0.standardizedFileURL.path == target }
        if !dragFiles.isEmpty, FileBox.shared.shownFiles != nil { FileBox.shared.show(dragFiles) }
    }

    /// Called by FileBox when a chip is closed or dropped so Backend.dragFiles stays in sync.
    func syncRemovedDragFile(_ file: URL) {
        let target = file.standardizedFileURL.path
        dragFiles.removeAll { $0.standardizedFileURL.path == target }
    }

    /// Attach a file dropped or picked by the user; wakes a sleeping or stopped backend automatically.
    func attachFile(_ path: String) {
        if !online {
            wake { [weak self] in self?.attachFile(path) }
            return
        }
        if state == "WAITING_USER_INPUT" {
            append("error", "질문에 먼저 답한 뒤에 파일을 놓아 주세요.")
            return
        }
        if state == "WAITING_APPROVAL" {
            append("error", "승인 여부를 먼저 선택한 뒤에 파일을 놓아 주세요.")
            return
        }
        guard idle else {
            append("error", "작업이 끝난 뒤에 파일을 놓아 주세요.")
            return
        }
        _ = send("attach", fields: ["path": path])
    }

    /// Force-restart the backend process (works even if the process appears online but MCP timed out).
    func restart() {
        asleep = false
        wakeRequested = false
        userCancelled = false
        reattachOnWake = nil
        attachment = nil
        dragFiles = []
        whenOnline = []
        pending = false
        approval = nil
        choices = []
        tool = ""
        state = "RESTARTING"
        session = UUID()  // invalidate stale stdout stream and old terminationHandler
        shutdown { [weak self] in self?.start() }
    }

    func append(_ role: String, _ text: String) {
        guard !text.isEmpty else { return }
        messages.append(ChatMessage(role: role, text: text))
        Toast.shared.show(role, text)
    }

    @discardableResult
    func send(_ action: String, fields: [String: Any] = [:]) -> Bool {
        guard let input else { return false }
        if action == "cancel" {
            if transcribing {
                voiceCancelled = true
            } else if state != "WAITING_APPROVAL" && state != "WAITING_USER_INPUT" {
                // Active cancel shuts down the worker cleanly; auto-restart so the app stays usable.
                userCancelled = true
            }
        }
        do {
            var value = fields
            value["action"] = action
            var data = try JSONSerialization.data(withJSONObject: value)
            data.append(10)
            try input.write(contentsOf: data)
            return true
        } catch {
            append("error", "백엔드 연결이 끊어졌습니다.")
            online = false
            return false
        }
    }

    func submit(_ text: String) {
        guard canSubmit, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        if send("submit", fields: ["text": text]) {
            pending = true
            choices = []
            // `/feedback 내용` is a note about the last answer: the attachment waits for a real command.
            if text.range(of: #"^\s*/feedback(\s|$)"#, options: [.regularExpression, .caseInsensitive]) == nil {
                attachment = nil
            }
            dragFiles = []
            append("user", text)
            Toast.shared.thinking("생각하는 중…")
        }
    }

    private var resetWhenIdle = false

    /// ⌘⇧O: drop the shown chat and the backend's follow-up memory. Busy or waiting work is cancelled first.
    func newConversation() {
        guard online else { return }
        if state != "IDLE" || pending {
            resetWhenIdle = true
            _ = send("cancel")
            return
        }
        resetWhenIdle = false
        guard send("reset") else { return }
        messages = []
        choices = []
        approval = nil
        attachment = nil
        dragFiles = []
        tool = ""
        Toast.shared.dismiss()
        ChoiceChips.shared.hide()
    }

    /// ⌘⇧R·⌘⇧L: the backend lists files itself; they come back as floating drag chips on the right.
    func quickList(_ sort: String, _ label: String) {
        if !online {
            wake { [weak self] in self?.quickList(sort, label) }
            return
        }
        guard online, state == "IDLE", !pending, send("quick_list", fields: ["sort": sort]) else { return }
        pending = true
        dragFiles = []
        append("user", label)
    }

    /// Hand a finished recording to the backend; it comes back as a `transcript` event.
    func sendVoice(_ clip: URL) {
        guard canSubmit else {
            try? FileManager.default.removeItem(at: clip)
            Toast.shared.show("error", state == "WAITING_APPROVAL"
                ? "승인 카드를 먼저 선택해 주세요."
                : "이전 작업이 끝난 뒤에 다시 말씀해 주세요.")
            return
        }
        guard send("voice", fields: ["path": clip.path]) else {
            try? FileManager.default.removeItem(at: clip)
            return
        }
        voiceClip = clip
        voiceCancelled = false
        pending = true
        transcribing = true
        Toast.shared.thinking("음성을 글로 바꾸는 중…", fresh: true)
    }

    func decide(_ approve: Bool) {
        guard !pending, let approval else { return }
        if send(approve ? "approve" : "reject", fields: ["approval_id": approval.approval_id]) {
            pending = true
            Toast.shared.thinking("처리하는 중…")
            self.approval = nil
        }
    }

    /// Starts a sleeping backend. `action` runs now if it is up, else once it reports its first state.
    func wake(then action: (() -> Void)? = nil) {
        if online { action?(); return }
        wakeRequested = true
        if let action { whenOnline.append(action) }
        start()  // no-op while already starting
    }

    /// Every state report restarts the countdown, so only a backend left idle for `sleepAfter` stops.
    private func scheduleSleep() {
        sleepTimer?.cancel()
        sleepTimer = Task { @MainActor in
            try? await Task.sleep(for: Self.sleepAfter)
            guard !Task.isCancelled else { return }
            // Waiting work or the chat in front: keep it up and look again later.
            guard idle, approval == nil, choices.isEmpty, !chatShown, !VoiceInput.shared.recording else {
                scheduleSleep()
                return
            }
            // ponytail: the backend's follow-up memory goes with it; the shown chat stays.
            asleep = true
            reattachOnWake = attachment
            shutdown {}
        }
    }

    func shutdown(terminating: Bool = false, _ finished: @escaping @MainActor () -> Void) {
        self.terminating = terminating
        shuttingDown = true
        userCancelled = false  // intentional shutdown (sleep, restart, quit) must never auto-restart
        wakeRequested = false
        guard let child = process else { shuttingDown = false; finished(); return }
        _ = send("shutdown")
        let handle = input
        input = nil
        online = false
        try? handle?.close()
        Task.detached { [weak self] in
            child.waitUntilExit()
            await MainActor.run {
                if self?.process === child { self?.process = nil }
                finished()
            }
        }
    }
}

@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    private var statusItem: NSStatusItem?

    // The menu bar icon keeps the app alive after the window is closed.
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationDidFinishLaunching(_ notification: Notification) {
        signal(SIGPIPE, SIG_IGN)  // writing to a dying backend pipe must return an error, never crash the app
        NSApp.setActivationPolicy(.accessory)  // menu bar only, no Dock icon
        Backend.shared.start()
        guard !UITest.active else { return }  // a test run must not catch the user's keys or add a menu icon
        VoiceInput.shared.install()
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.target = self
        item.button?.action = #selector(statusClicked)
        item.button?.sendAction(on: [.leftMouseUp])  // right-click does nothing
        statusItem = item
        refreshIcon()
        // Login launch (--background) starts hidden; the window opens from the menu.
        if CommandLine.arguments.contains("--background") {
            DispatchQueue.main.async { NSApp.windows.forEach { $0.orderOut(nil) } }
        }
    }

    private func refreshIcon() {
        let on = VoiceInput.shared.enabled
        let image = NSImage(systemSymbolName: on ? "mic.fill" : "mic.slash", accessibilityDescription: "음성 키")
        image?.isTemplate = true
        statusItem?.button?.image = image
        statusItem?.button?.toolTip = on ? "음성 키 감지 켜짐" : "음성 키 감지 꺼짐"
    }

    /// Left click opens the menu (toggle, open window, quit); right click is ignored.
    @objc private func statusClicked() {
        let menu = NSMenu()
        let toggle = menu.addItem(withTitle: VoiceInput.shared.enabled ? "음성 키 끄기" : "음성 키 켜기",
                                  action: #selector(toggleVoice), keyEquivalent: "")
        toggle.target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: "창 열기", action: #selector(openWindow), keyEquivalent: "").target = self
        menu.addItem(withTitle: "종료", action: #selector(quit), keyEquivalent: "").target = self
        statusItem?.menu = menu
        statusItem?.button?.performClick(nil)
        statusItem?.menu = nil
    }

    @objc private func toggleVoice() {
        VoiceInput.shared.enabled.toggle()
        refreshIcon()
    }

    @objc private func openWindow() { Self.showChat() }

    static func showChat() {
        Backend.shared.wake()
        NSApp.activate()
        // The app also owns small helper windows (status item, 64pt stub): pick the chat window by title.
        NSApp.windows.first { $0.title == "Symbio" }?.makeKeyAndOrderFront(nil)
    }

    @objc private func quit() { NSApp.terminate(nil) }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        VoiceInput.shared.discard()  // a clip still being recorded must not stay in the temp folder
        guard Backend.shared.running else { return .terminateNow }
        Backend.shared.shutdown(terminating: true) { sender.reply(toApplicationShouldTerminate: true) }
        return .terminateLater
    }
}
