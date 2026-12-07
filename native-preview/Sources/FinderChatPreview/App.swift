import AppKit
import SwiftUI
import UniformTypeIdentifiers

final class Draft: ObservableObject {
    @Published var text = ""
    @Published var panelDropTargeted = false
    @Published var fieldDropTargeted = false
    var dropTargeted: Bool { panelDropTargeted || fieldDropTargeted }
}

@main
struct FinderChatPreviewApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    var body: some Scene {
        Window("Symbio", id: "assistant") {
            ChatPanel().frame(minWidth: 360, minHeight: 480)
        }
        .defaultSize(width: 360, height: 560)
        .windowToolbarStyle(.unifiedCompact)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("새 대화") { Backend.shared.newConversation() }
                    .keyboardShortcut("o", modifiers: [.command, .shift])
                Button("최근 파일") { Backend.shared.quickList("modified", "최근 파일") }
                    .keyboardShortcut("r", modifiers: [.command, .shift])
                Button("용량 큰 파일") { Backend.shared.quickList("size", "용량 큰 파일") }
                    .keyboardShortcut("l", modifiers: [.command, .shift])
            }
        }
    }
}

private struct ChatPanel: View {
    @StateObject private var backend = Backend.shared
    @StateObject private var voice = VoiceInput.shared
    @StateObject private var draft = Draft()  // @State 매크로는 Xcode 없이 빌드 불가

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                Image(systemName: "folder.fill").foregroundStyle(.secondary)
                Text(backend.folders.map { URL(fileURLWithPath: $0).lastPathComponent }.joined(separator: ", "))
                    .font(.callout).lineLimit(2)
                Spacer(minLength: 0)
            }
            .padding(.horizontal, 16).padding(.vertical, 10).background(.bar)
            .help(backend.folders.joined(separator: "\n"))
            Divider()
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 16) {
                        status
                        if backend.messages.isEmpty {
                            Text("파일을 찾거나 요약해 보세요.")
                                .foregroundStyle(.secondary).font(.callout)
                        }
                        ForEach(backend.messages) { message in
                            messageView(message)
                        }
                        ForEach(Array(backend.choices.enumerated()), id: \.offset) { index, label in
                            Button { backend.submit("\(index + 1)번") } label: {
                                HStack {
                                    Text("\(index + 1)").foregroundStyle(.secondary)
                                    Text(label).font(.callout).multilineTextAlignment(.leading)
                                    Spacer(minLength: 0)
                                }
                                .padding(10).frame(maxWidth: .infinity, alignment: .leading)
                                .background(.quaternary, in: RoundedRectangle(cornerRadius: 10))
                            }
                            .buttonStyle(.plain).disabled(!backend.canSubmit)
                        }
                        ForEach(backend.dragFiles, id: \.self) { dragChip($0) }
                        if let approval = backend.approval { approvalView(approval) }
                        Color.clear.frame(height: 1).id("bottom")
                    }
                    .padding(16).frame(maxWidth: .infinity, alignment: .leading)
                }
                .textSelection(.enabled)
                .onChange(of: backend.messages.count) { _, _ in proxy.scrollTo("bottom", anchor: .bottom) }
                .onChange(of: backend.approval?.approval_id) { _, _ in proxy.scrollTo("bottom", anchor: .bottom) }
                .onChange(of: backend.dragFiles.count) { _, _ in proxy.scrollTo("bottom", anchor: .bottom) }
            }
            Divider()
            composer
        }
        .background(Color(nsColor: .textBackgroundColor))
        .overlay {
            if draft.dropTargeted {
                let canAccept = backend.idle || !backend.online
                let tint: Color = canAccept ? .accentColor : .orange
                let label = canAccept
                    ? (backend.online ? "여기에 파일을 놓아 첨부하세요" : "놓으면 다시 연결한 뒤 첨부해요")
                    : (backend.state == "WAITING_USER_INPUT" ? "질문에 먼저 답한 뒤에 첨부할 수 있어요"
                       : (backend.state == "WAITING_APPROVAL" ? "승인 여부를 먼저 선택한 뒤에 첨부할 수 있어요"
                          : "작업이 끝난 뒤에 첨부할 수 있어요"))
                ZStack {
                    RoundedRectangle(cornerRadius: 12)
                        .fill(tint.opacity(0.08))
                        .overlay {
                            RoundedRectangle(cornerRadius: 12)
                                .strokeBorder(tint, style: StrokeStyle(lineWidth: 2, dash: [6, 4]))
                        }
                        .padding(8)
                    Label(label, systemImage: canAccept ? "arrow.down.doc.fill" : "clock")
                        .font(.callout.weight(.semibold))
                        .foregroundStyle(tint)
                        .padding(.horizontal, 14).padding(.vertical, 10)
                        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 10))
                }
                .allowsHitTesting(false)
            }
        }
        .toolbar {
            ToolbarItem(placement: .primaryAction) {
                Menu {
                    Button("최근 작업 되돌리기", systemImage: "arrow.uturn.backward") {
                        if backend.send("undo") {
                            backend.pending = true
                            Toast.shared.thinking("되돌리는 중…")
                        }
                    }.disabled(!backend.idle)
                    Button("연결 다시 시작", systemImage: "arrow.clockwise") { backend.restart() }
                        .disabled(backend.state == "STARTING" || backend.state == "RESTARTING")
                } label: { Image(systemName: "ellipsis") }
            }
        }
        .task { backend.start(); voice.install() }
        .onDrop(of: [.fileURL], isTargeted: $draft.panelDropTargeted) { handleDrop($0) }
    }

    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        draft.panelDropTargeted = false
        draft.fieldDropTargeted = false
        guard !providers.isEmpty else { return false }
        if providers.count > 1 {
            backend.append("error", "파일은 한 번에 하나씩만 첨부할 수 있어요.")
            return false
        }
        let provider = providers[0]
        guard provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) else {
            backend.append("error", "파일만 첨부할 수 있어요. Finder에서 파일 하나를 끌어다 놓아 주세요.")
            return false
        }
        extractDroppedFilePath(from: provider) { path in
            Task { @MainActor in
                guard let path, !path.isEmpty else {
                    backend.append("error", "파일 경로를 읽지 못했습니다. Finder에서 파일 하나를 끌어다 놓아 주세요.")
                    return
                }
                backend.attachFile(path)
            }
        }
        return true
    }

    private var status: some View {
        HStack(spacing: 6) {
            Circle().fill(backend.online ? .green : .orange).frame(width: 5, height: 5)
            Text(statusText).font(.caption).foregroundStyle(.secondary)
            Spacer()
            if backend.pending || ["PLANNING", "EXECUTING_TOOL"].contains(backend.state) {
                ProgressView().controlSize(.small)
                Button("취소") { _ = backend.send("cancel") }.controlSize(.small)
            }
        }
    }

    private var statusText: String {
        if voice.recording { return "듣는 중 · 오른쪽 옵션 키를 떼면 전송돼요" }
        if backend.transcribing { return "음성을 글로 바꾸는 중" }
        if !backend.tool.isEmpty { return "작업 중 · \(backend.tool)" }
        switch backend.state {
        case "IDLE": return "준비됨"
        case "WAITING_APPROVAL": return "승인이 필요해요"
        case "WAITING_USER_INPUT": return "답변이 필요해요"
        case "PLANNING", "RESUMING_PLAN": return "요청을 처리하고 있어요"
        case "RESTARTING": return "연결 다시 시작 중"
        case "STOPPED": return "연결 종료 · 메뉴에서 다시 시작하세요"
        case "SLEEPING": return "쉬는 중 · 쓰면 바로 깨어나요"
        default: return "연결 준비 중"
        }
    }

    @ViewBuilder
    private func messageView(_ message: ChatMessage) -> some View {
        if message.role == "user" {
            HStack {
                Spacer(minLength: 32)
                Text(message.text).font(.callout).padding(12)
                    .background(.quaternary, in: RoundedRectangle(cornerRadius: 12))
            }
        } else {
            Text((try? AttributedString(markdown: message.text,
                options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace)))
                ?? AttributedString(message.text))
                .font(.callout).lineSpacing(4)
                .foregroundStyle(message.role == "error" ? Color.red : Color.primary)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    /// Title, symbol and button text per operation; path operations show source and destination.
    private func approvalStyle(_ operation: String) -> (title: String, symbol: String, button: String) {
        switch operation {
        case "delete": return ("파일 삭제 승인", "trash", "승인하고 삭제")
        case "move": return ("파일 이동 승인", "arrow.right.circle", "승인하고 이동")
        case "copy": return ("파일 복사 승인", "doc.on.doc", "승인하고 복사")
        case "mkdir": return ("폴더 생성 승인", "folder.badge.plus", "승인하고 생성")
        case "convert": return ("파일 변환 승인", "arrow.triangle.2.circlepath", "승인하고 변환")
        default: return ("파일 변경 승인", "doc.badge.plus", "승인하고 실행")
        }
    }

    private func approvalView(_ approval: Approval) -> some View {
        let style = approvalStyle(approval.operation)
        let isPathOperation = ["move", "copy", "mkdir"].contains(approval.operation)
        return VStack(alignment: .leading, spacing: 10) {
            Label(style.title, systemImage: style.symbol).font(.headline)
            if isPathOperation {
                if let source = approval.targets.first {
                    Text("원본").font(.caption).foregroundStyle(.secondary)
                    Text(source).font(.caption).textSelection(.enabled)
                }
                Text(approval.operation == "mkdir" ? "만들 폴더" : "목적지")
                    .font(.caption).foregroundStyle(.secondary)
                Text(approval.target).font(.caption).textSelection(.enabled)
                Text("기존 경로를 덮어쓰지 않으며 Undo로 되돌릴 수 있습니다.")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                Text(approval.target).font(.caption).textSelection(.enabled)
                if !approval.targets.isEmpty {
                    Text("대상 \(approval.targets.count)개").font(.callout.weight(.medium))
                    ForEach(Array(approval.targets.enumerated()), id: \.offset) { index, path in
                        Text("\(index + 1). \(path)").font(.caption).textSelection(.enabled)
                        if let previews = approval.previews, index < previews.count {
                            Text(previews[index]).font(.caption.monospaced()).foregroundStyle(.secondary)
                                .lineLimit(4).padding(.leading, 12).textSelection(.enabled)
                        }
                    }
                }
                if !approval.preview.isEmpty {
                    Text(approval.preview).font(.callout).textSelection(.enabled)
                    if approval.truncated { Text("미리보기 일부만 표시").font(.caption).foregroundStyle(.secondary) }
                }
                Text("\(approval.characters)자 · \(approval.operation)").font(.caption).foregroundStyle(.secondary)
            }
            HStack {
                Spacer()
                Button("거절") { backend.decide(false) }.buttonStyle(.bordered)
                Button(style.button) { backend.decide(true) }.buttonStyle(.borderedProminent)
            }.disabled(backend.pending)
        }
        .padding(12).background(.quaternary, in: RoundedRectangle(cornerRadius: 10))
    }

    /// A chip the user drags into any app (Cursor, Slack, Finder …) to copy the result file there.
    private func dragChip(_ file: URL) -> some View {
        let duplicateName = backend.dragFiles.filter { $0.lastPathComponent == file.lastPathComponent }.count > 1
        let title = duplicateName
            ? "\(file.deletingLastPathComponent().lastPathComponent)/\(file.lastPathComponent)"
            : file.lastPathComponent
        let tip = "\(file.path)\n끌어서 Finder·메일·슬랙 등에 복사하세요"
        return HStack(spacing: 8) {
            HStack(spacing: 8) {
                Image(nsImage: NSWorkspace.shared.icon(forFile: file.path)).resizable().frame(width: 20, height: 20)
                VStack(alignment: .leading, spacing: 1) {
                    Text(title).font(.callout).lineLimit(1).truncationMode(.middle)
                    Text("끌어서 다른 앱에 복사").font(.caption2).foregroundStyle(.secondary)
                }
                Spacer(minLength: 0)
                Image(systemName: "arrow.up.forward.app").foregroundStyle(.secondary)
            }
            .contentShape(Rectangle())
            .overlay {
                CopyOnlyDragArea(file: file, toolTip: tip) { missing in
                    backend.removeDragFile(missing)
                    backend.append("error", "파일을 찾을 수 없어 칩을 닫았습니다: \(missing.lastPathComponent)")
                }
            }
            Button { backend.removeDragFile(file) } label: {
                Image(systemName: "xmark").font(.caption).foregroundStyle(.secondary)
            }
            .buttonStyle(.borderless)
            .help("칩 닫기")
        }
        .padding(10).background(Color.purple.opacity(0.18), in: RoundedRectangle(cornerRadius: 10))
    }

    private var composer: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let path = backend.attachment {
                let url = URL(fileURLWithPath: path)
                HStack(spacing: 6) {
                    Image(nsImage: NSWorkspace.shared.icon(forFile: path)).resizable().frame(width: 16, height: 16)
                    Text(url.lastPathComponent).font(.caption.weight(.medium)).lineLimit(1).truncationMode(.middle)
                    Spacer()
                    Button { _ = backend.send("detach") } label: { Image(systemName: "xmark").font(.caption2) }
                        .buttonStyle(.borderless).disabled(!backend.idle).help("첨부 해제")
                }
                .padding(.horizontal, 8).padding(.vertical, 5)
                .background(.quaternary, in: RoundedRectangle(cornerRadius: 8))
                .help(path)
            }
            HStack(alignment: .bottom, spacing: 8) {
                Button(action: attach) { Image(systemName: "paperclip") }
                    .buttonStyle(.borderless).disabled(!backend.idle).help("파일 첨부")
                TextField(backend.state == "WAITING_USER_INPUT" ? "답변을 입력하세요" : "명령을 입력하세요",
                          text: $draft.text, axis: .vertical)
                    .textFieldStyle(.plain).lineLimit(1...3).onSubmit(submit)
                    .onDrop(of: [.fileURL], isTargeted: $draft.fieldDropTargeted) { handleDrop($0) }
                Button(action: submit) { Image(systemName: "arrow.up") }
                    .buttonStyle(.borderedProminent).buttonBorderShape(.circle)
                    .disabled((!backend.canSubmit && !["SLEEPING", "STOPPED"].contains(backend.state))
                              || draft.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
            .padding(10)
            .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 14))
            .overlay { RoundedRectangle(cornerRadius: 14).strokeBorder(.separator, lineWidth: 0.5) }
            Text("파일 변경은 승인 후 실행됩니다").font(.system(size: 10)).foregroundStyle(.secondary)
        }.padding(12).background(.bar)
    }

    private func submit() {
        let raw = draft.text
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if !backend.online, ["SLEEPING", "STOPPED"].contains(backend.state) {
            draft.text = ""
            if let path = droppedPathText(trimmed) {
                backend.attachFile(path)
            } else {
                backend.wake { backend.submit(raw) }
            }
            return
        }
        guard backend.canSubmit else { return }
        // If Finder dropped a file onto the focused TextField as a raw path/file-URL, attach it safely.
        if backend.idle, let path = droppedPathText(trimmed) {
            draft.text = ""
            backend.attachFile(path)
            return
        }
        backend.submit(raw)
        draft.text = ""
    }

    private func droppedPathText(_ raw: String) -> String? {
        guard !raw.isEmpty, !raw.contains("\n") else { return nil }
        var text = raw
        if (text.hasPrefix("'") && text.hasSuffix("'")) || (text.hasPrefix("\"") && text.hasSuffix("\"")),
           text.count >= 2 {
            text = String(text.dropFirst().dropLast())
        }
        var unescaped = text
        for ch in [" ", "(", ")", "[", "]", "&", "'", "\"", ";"] {
            unescaped = unescaped.replacingOccurrences(of: "\\" + ch, with: ch)
        }
        let candidate: String
        if text.hasPrefix("file://"), let url = URL(string: text), url.isFileURL {
            candidate = ((url as NSURL).filePathURL ?? url).standardizedFileURL.path
        } else if unescaped.hasPrefix("/") {
            candidate = URL(fileURLWithPath: unescaped).standardizedFileURL.path
        } else {
            return nil
        }
        var info = stat()
        guard lstat(candidate, &info) == 0 else { return nil }
        return candidate
    }

    private func attach() {
        let panel = NSOpenPanel()
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = false
        if let first = backend.folders.first {
            panel.directoryURL = URL(fileURLWithPath: first, isDirectory: true)
        }
        panel.begin { response in
            guard response == .OK, let url = panel.url else { return }
            let path = ((url as NSURL).filePathURL ?? url).standardizedFileURL.path
            Task { @MainActor in backend.attachFile(path) }
        }
    }
}

/// Copy-only NSDraggingSource wrapper for in-chat result chips so Finder never moves originals out of allowed folders.
private struct CopyOnlyDragArea: NSViewRepresentable {
    let file: URL
    let toolTip: String
    let onMissing: @MainActor (URL) -> Void
    var onDropped: (@MainActor (URL) -> Void)? = nil

    func makeNSView(context: Context) -> FileChip {
        let view = FileChip(frame: .zero)
        view.highlightOnHover = false
        updateNSView(view, context: context)
        return view
    }

    func updateNSView(_ view: FileChip, context: Context) {
        view.file = file
        view.toolTip = toolTip
        let missingHandler = onMissing
        view.onMissing = { missing in
            Task { @MainActor in missingHandler(missing) }
        }
        if let dropHandler = onDropped {
            view.onDropped = { dropped in
                Task { @MainActor in dropHandler(dropped) }
            }
        } else {
            view.onDropped = nil
        }
    }
}

/// Extracts a regular file path from a dropped NSItemProvider, handling Finder's Data/file-reference URLs.
private func parseDroppedURL(_ item: (any NSSecureCoding)?) -> URL? {
    switch item {
    case let data as Data:
        return URL(dataRepresentation: data, relativeTo: nil)
            ?? String(data: data, encoding: .utf8).flatMap { raw in
                let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
                return trimmed.hasPrefix("/") ? URL(fileURLWithPath: trimmed) : URL(string: trimmed)
            }
    case let url as URL:
        return url
    case let nsurl as NSURL:
        return nsurl as URL
    case let text as String:
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.hasPrefix("/") ? URL(fileURLWithPath: trimmed) : URL(string: trimmed)
    default:
        return nil
    }
}

private func extractDroppedFilePath(from provider: NSItemProvider, completion: @escaping @Sendable (String?) -> Void) {
    provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
        guard let url = parseDroppedURL(item), url.isFileURL else {
            completion(nil)
            return
        }
        completion(((url as NSURL).filePathURL ?? url).standardizedFileURL.path)
    }
}
