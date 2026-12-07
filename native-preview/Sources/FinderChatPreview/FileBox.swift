import AppKit

/// Floating stack of file chips (one per file), shown over every app and full-screen space so the user
/// can drag a file out without bringing Symbio forward. Plain AppKit like Toast (NSHostingView crashed).
@MainActor
final class FileBox {
    static let shared = FileBox()
    private var panel: NSPanel?
    private var files: [URL] = []
    /// File names while the box is on screen (UI test snapshot).
    var shownFiles: [String]? { panel?.isVisible == true ? files.map(\.lastPathComponent) : nil }

    /// Empty hides the box; the caller has already checked every file is inside an allowed folder.
    func show(_ files: [URL]) {
        // Keep only existing regular files, removing duplicates while preserving order.
        var seen: Set<String> = []
        let valid = files.filter { url in
            let path = url.standardizedFileURL.path
            guard seen.insert(path).inserted else { return false }
            var info = stat()
            return lstat(path, &info) == 0 && (info.st_mode & S_IFMT) == S_IFREG
        }
        self.files = valid
        guard !valid.isEmpty else { panel?.orderOut(nil); return }
        let panel = panel ?? makePanel()
        let duplicateNames = Set(Dictionary(grouping: valid, by: \.lastPathComponent)
            .filter { $0.value.count > 1 }.keys)
        let count = CGFloat(valid.count)
        let height = count * ChipStyle.height + (count - 1) * ChipStyle.gap
        let root = NSView(frame: NSRect(x: 0, y: 0, width: ChipStyle.width, height: height))
        for (index, file) in valid.enumerated() {
            let top = height - CGFloat(index + 1) * ChipStyle.height - CGFloat(index) * ChipStyle.gap
            let showParent = duplicateNames.contains(file.lastPathComponent)
            root.addSubview(row(file, index: index, y: top, showParent: showParent))
        }
        panel.contentView = root
        let targetScreen: NSScreen? = UITest.active
            ? (NSScreen.main ?? NSScreen.screens.first)
            : (NSScreen.screens.first { NSMouseInRect(NSEvent.mouseLocation, $0.frame, false) }
               ?? NSScreen.main ?? NSScreen.screens.first)
        if let area = targetScreen?.visibleFrame {
            panel.setFrame(NSRect(x: area.maxX - ChipStyle.width - ChipStyle.margin, y: area.minY + ChipStyle.margin,
                                  width: ChipStyle.width, height: height), display: true)
        }
        panel.orderFrontRegardless()
    }

    @objc private func close(_ sender: NSButton) {
        guard files.indices.contains(sender.tag) else { return }
        drop(file: files[sender.tag])
    }

    private func drop(file target: URL) {
        let targetPath = target.standardizedFileURL.path
        let rest = files.filter { $0.standardizedFileURL.path != targetPath }
        guard rest.count != files.count else { return }
        show(rest)
        Backend.shared.syncRemovedDragFile(target)
    }

    private func row(_ file: URL, index: Int, y: CGFloat, showParent: Bool) -> NSView {
        let size = NSSize(width: ChipStyle.width, height: ChipStyle.height)
        let box = NSVisualEffectView(frame: NSRect(origin: NSPoint(x: 0, y: y), size: size))
        box.material = .hudWindow
        box.state = .active
        box.wantsLayer = true
        box.layer?.cornerRadius = ChipStyle.radius
        box.layer?.masksToBounds = true
        let chip = FileChip(frame: box.bounds)
        chip.file = file
        chip.toolTip = "\(file.path)\n끌어서 Finder·메일·슬랙 등에 복사하세요"
        // Deferred: the drop callback runs inside the chip's own drag session, which show() replaces.
        chip.onDropped = { [weak self] droppedFile in
            Task { @MainActor in self?.drop(file: droppedFile) }
        }
        chip.onMissing = { [weak self] missingFile in
            Task { @MainActor in
                self?.drop(file: missingFile)
                Toast.shared.show("error", "파일을 찾을 수 없어 칩을 닫았습니다: \(missingFile.lastPathComponent)")
            }
        }
        let icon = NSImageView(image: NSWorkspace.shared.icon(forFile: file.path))
        icon.frame = NSRect(x: 12, y: 10, width: 24, height: 24)
        let displayTitle = showParent
            ? "\(file.deletingLastPathComponent().lastPathComponent)/\(file.lastPathComponent)"
            : file.lastPathComponent
        let name = NSTextField(labelWithString: displayTitle)
        name.font = .systemFont(ofSize: 13, weight: .medium)
        name.lineBreakMode = .byTruncatingMiddle
        name.frame = NSRect(x: 44, y: 12, width: ChipStyle.width - 84, height: 20)
        for view in [icon, name] as [NSView] { chip.addSubview(view) }
        let close = NSButton(image: NSImage(systemSymbolName: "xmark", accessibilityDescription: "닫기")!,
                             target: self, action: #selector(close(_:)))
        close.tag = index
        close.isBordered = false
        close.toolTip = "칩 닫기"
        close.frame = NSRect(x: ChipStyle.width - 32, y: 12, width: 20, height: 20)
        box.addSubview(chip)
        box.addSubview(close)
        return box
    }

    private func makePanel() -> NSPanel {
        let panel = NSPanel(contentRect: NSRect(x: 0, y: 0, width: ChipStyle.width, height: ChipStyle.height),
                            styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.level = .statusBar
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.hidesOnDeactivate = false
        panel.becomesKeyOnlyIfNeeded = true
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        self.panel = panel
        return panel
    }
}

/// The draggable part of a result chip: copy-only drag source shared by FileBox and the chat panel.
final class FileChip: NSView, NSDraggingSource {
    var file: URL?
    var onDropped: (@MainActor (URL) -> Void)?
    var onMissing: (@MainActor (URL) -> Void)?
    var highlightOnHover = true
    private var dragOrigin: NSPoint?
    private var isDragging = false
    private static let dragThreshold: CGFloat = 3

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
    }

    required init?(coder: NSCoder) { fatalError() }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        for area in trackingAreas { removeTrackingArea(area) }
        addTrackingArea(NSTrackingArea(
            rect: .zero, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect],
            owner: self, userInfo: nil))
    }

    override func resetCursorRects() {
        addCursorRect(bounds, cursor: .openHand)
    }

    override func mouseEntered(with event: NSEvent) {
        if highlightOnHover {
            layer?.backgroundColor = NSColor.controlAccentColor.withAlphaComponent(0.12).cgColor
        }
    }

    override func mouseExited(with event: NSEvent) {
        if !isDragging { layer?.backgroundColor = nil }
    }

    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }  // drag on the first click
    override func hitTest(_ point: NSPoint) -> NSView? { frame.contains(point) ? self : nil }

    override func mouseDown(with event: NSEvent) {
        dragOrigin = convert(event.locationInWindow, from: nil)
        isDragging = false
    }

    override func mouseUp(with event: NSEvent) {
        dragOrigin = nil
        isDragging = false
    }

    override func mouseDragged(with event: NSEvent) {
        guard !isDragging, let origin = dragOrigin, let file else { return }
        let current = convert(event.locationInWindow, from: nil)
        if hypot(current.x - origin.x, current.y - origin.y) < Self.dragThreshold {
            return
        }
        guard Self.isSafeRegularFile(file) else {
            dragOrigin = nil
            onMissing?(file)
            return
        }
        isDragging = true
        let item = NSDraggingItem(pasteboardWriter: file as NSURL)
        let icon = NSWorkspace.shared.icon(forFile: file.path)
        icon.size = NSSize(width: 32, height: 32)
        item.setDraggingFrame(NSRect(x: current.x - 16, y: current.y - 16, width: 32, height: 32), contents: icon)
        beginDraggingSession(with: [item], event: event, source: self)
    }

    /// Rejects missing files, non-regular files, and leaf or ancestor symlink swaps via POSIX realpath.
    private static func isSafeRegularFile(_ file: URL) -> Bool {
        let path = file.standardizedFileURL.path
        var info = stat()
        guard lstat(path, &info) == 0, (info.st_mode & S_IFMT) == S_IFREG else { return false }
        guard let ptr = realpath(path, nil) else { return false }
        defer { free(ptr) }
        return String(cString: ptr) == path
    }

    func draggingSession(_ session: NSDraggingSession,
                         sourceOperationMaskFor context: NSDraggingContext) -> NSDragOperation {
        // Strictly .copy: including .generic lets Finder move files out of allowed folders on the same volume.
        .copy
    }

    func draggingSession(_ session: NSDraggingSession, endedAt screenPoint: NSPoint,
                         operation: NSDragOperation) {
        isDragging = false
        dragOrigin = nil
        layer?.backgroundColor = nil
        if operation != [], let file { onDropped?(file) }
    }
}
