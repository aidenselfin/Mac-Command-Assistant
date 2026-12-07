import Foundation
import SymbioCore
import SymbioPlanner
import SymbioRuntime
import Testing
@testable import SymbioApp

/// tests/test_ui.py, the parts the bridge uses: the runtime worker, rendering and display_path.
/// The Tk presenter tests are not ported (UIPresenter is not ported).

final class BlockingModel: ModelClient, @unchecked Sendable {  // flags behind `lock`
    private let lock = NSLock()
    private var flags = (entered: false, cancelled: false)
    var entered: Bool { lock.withLock { flags.entered } }
    var cancelled: Bool { lock.withLock { flags.cancelled } }

    func generate(
        _ messages: [JSON], _ tools: [ToolDefinition], allowTools: Bool, allowClarification: Bool
    ) async throws -> ModelTurn {
        lock.withLock { flags.entered = true }
        do {
            try await Task.sleep(for: .seconds(3600))
        } catch {
            lock.withLock { flags.cancelled = true }
            throw error
        }
        return ModelTurn("never", [])
    }
}

private func worker(_ config: Config, _ manager: FakeManager, _ model: any ModelClient)
    -> (AsyncRuntimeWorker, BlockingQueue<UIMessage>)
{
    let messages = BlockingQueue<UIMessage>()
    let worker = AsyncRuntimeWorker(
        config, send: { messages.put($0) }, managerFactory: { _ in manager }, modelFactory: { _, _ in model },
        feedbackFactory: { _, _ in nil }, journalFactory: { _ in nil })
    return (worker, messages)
}

private func until(_ condition: () -> Bool) async {
    for _ in 0..<500 where !condition() { try? await Task.sleep(for: .milliseconds(10)) }
}

@Test func workerActiveCancelClosesTheOwnedManager() async throws {
    let manager = FakeManager(), model = BlockingModel()
    let (worker, messages) = worker(try makeConfig(), manager, model)
    worker.start()
    let (ready, _) = await waitFor(messages, isState)
    guard case .state(.idle)? = ready else { Issue.record("not ready: \(String(describing: ready))"); return }

    #expect(worker.submit("파일 목록"))
    await until { model.entered }
    #expect(worker.cancelActive())
    let (stopped, seen) = await waitFor(messages, isStopped)
    await worker.shutdown()

    guard case .stopped(true)? = stopped else { Issue.record("not stopped: \(String(describing: stopped))"); return }
    #expect(model.cancelled)
    #expect(manager.closed)
    #expect(seen.contains {
        if case .notice("요청을 중단하고 실행 중인 도구를 정리했습니다.") = $0 { return true }
        return false
    })
}

@Test func workerNormalShutdownClosesOwnedResources() async throws {
    let manager = FakeManager()
    let (worker, messages) = worker(try makeConfig(), manager, ScriptedModel([]))
    worker.start()
    _ = await waitFor(messages, isState)
    await worker.shutdown()
    #expect(manager.closed)
    guard case .stopped(false)? = messages.all().last else { Issue.record("no stop"); return }
}

@Test func workerShutdownBeforeReadyStillStops() async throws {
    let manager = FakeManager()
    let (worker, messages) = worker(try makeConfig(), manager, ScriptedModel([]))
    worker.start()
    await worker.shutdown()
    #expect(messages.all().contains(where: isStopped))
}

@Test func workerExceptionIsRedactedAndClosesOwnedResources() async throws {
    let manager = FakeManager()
    let (worker, messages) = worker(try makeConfig(), manager, ScriptedModel(failing: [Boom(message: "raw-provider-secret")]))
    worker.start()
    _ = await waitFor(messages, isState)
    #expect(worker.submit("실패 요청"))
    let (stopped, seen) = await waitFor(messages, isStopped)
    await worker.shutdown()

    let failures = seen.compactMap { message -> String? in if case let .failure(text) = message { return text }; return nil }
    guard case .stopped(true)? = stopped else { Issue.record("not stopped"); return }
    #expect(failures.count == 1)
    #expect(failures.first?.contains("Boom") == true)
    #expect(failures.first?.contains("raw-provider-secret") == false)
    #expect(manager.closed)
}

@Test func workerPlannerErrorIsReportedAndKeepsTheWindowOpen() async throws {
    let manager = FakeManager()
    let failure = PlannerError("LLM API 요청 실패 (HTTP 404)")
    let (worker, messages) = worker(try makeConfig(), manager, ScriptedModel(failing: [failure, failure]))
    worker.start()
    _ = await waitFor(messages, isState)
    for _ in 0..<2 {  // still accepts commands after the first failure
        #expect(worker.submit("실패 요청"))
        let (outcome, seen) = await waitFor(messages, isOutcome)
        guard case .outcome(.outcome(.error("LLM API 요청 실패 (HTTP 404)")))? = outcome else {
            Issue.record("unexpected: \(String(describing: outcome))")
            return
        }
        #expect(!seen.contains { isFailure($0) || isStopped($0) })
    }
    #expect(!manager.closed)
    await worker.shutdown()
}

@Test func workerAttachChecksThePathAndReportsBack() async throws {
    let config = try makeConfig()
    let file = config.root.appendingPathComponent("내 파일.md")
    try Data("x".utf8).write(to: file)
    let (worker, messages) = worker(config, FakeManager(), ScriptedModel([]))
    worker.start()
    _ = await waitFor(messages, isState)

    #expect(worker.attach(file.path))
    let (accepted, _) = await waitFor(messages, isAttachment)
    guard case let .attachment(path, nil)? = accepted else { Issue.record("not accepted"); return }
    #expect(path == file.path)

    #expect(worker.attach(config.root.deletingLastPathComponent().appendingPathComponent("밖.txt").path))
    let (refused, _) = await waitFor(messages, isAttachment)
    await worker.shutdown()
    guard case let .attachment(nil, text?)? = refused else { Issue.record("not refused"); return }
    #expect(text.contains("요청을 거부"))
}

@Test func workerCallsEnsureConnectedBeforeCommands() async throws {
    let manager = FakeManager(reconnectResults: [
        .success(false),
        .success(true),
        .failure(Boom(message: "mcp dead")),
    ])
    let model = ScriptedModel([ModelTurn("첫 번째 완료", []), ModelTurn("두 번째 완료", []), ModelTurn("실행되면 안 됨", [])])
    let (firstWorker, messages) = worker(try makeConfig(), manager, model)
    firstWorker.start()
    _ = await waitFor(messages, isState)

    var allSeen: [UIMessage] = []
    for text in ["첫 명령", "둘째 명령"] {
        #expect(firstWorker.submit(text))
        let (_, seen) = await waitFor(messages, isOutcome)
        allSeen.append(contentsOf: seen)
    }
    let beforeUndo = manager.ensureCount
    #expect(firstWorker.undoLastWrite())
    _ = await waitFor(messages, isOutcome)
    #expect(manager.ensureCount == beforeUndo)  // local SQLite undo skips MCP reconnect

    // Reconnect failure returns an error immediately without running action(controller) on a dead MCP.
    #expect(firstWorker.submit("셋째 명령"))
    let (failedOutcome, _) = await waitFor(messages, isOutcome)
    await firstWorker.shutdown()

    #expect(manager.ensureCount == 3)
    #expect(allSeen.contains {
        if case .notice("파일 도구 연결을 다시 열었어요.") = $0 { return true }
        return false
    })
    guard case let .outcome(.outcome(.error(errorText)))? = failedOutcome else {
        Issue.record("expected reconnect error outcome, got: \(String(describing: failedOutcome))")
        return
    }
    #expect(errorText.contains("다시 연결하지 못했어요"))

    // R4-P0-2: rejectPending skips MCP, and a reconnect failure during WAITING_APPROVAL cleans up to .idle.
    let approvalConfig = try makeConfig()
    let note = approvalConfig.root.appendingPathComponent("note.txt")
    try Data("x".utf8).write(to: note)
    let approvalManager = FakeManager(
        tools: [tool("filesystem__read_text_file"), tool("filesystem__write_file")],
        reconnectResults: [.success(false), .success(false), .failure(Boom(message: "mcp dead"))]
    )
    let approvalModel = ScriptedModel([
        writeTurn(approvalConfig.path("out1.txt"), "one"),
        ModelTurn(nil, [ToolCall("read", "filesystem__read_text_file",
                                 (["path": .string(note.path)] as JSON).dumps())]),
        writeTurn(approvalConfig.path("out2.txt"), "two"),
    ])
    let (approvalWorker, approvalMsgs) = worker(approvalConfig, approvalManager, approvalModel)
    approvalWorker.start()
    _ = await waitFor(approvalMsgs, isState)

    #expect(approvalWorker.submit("out1.txt에 저장해줘"))
    let (pending1, _) = await waitFor(approvalMsgs, isOutcome)
    guard case .outcome(.outcome(.approvalRequired))? = pending1 else {
        Issue.record("expected approvalRequired, got: \(String(describing: pending1))")
        await approvalWorker.shutdown()
        return
    }
    let beforeReject = approvalManager.ensureCount
    #expect(approvalWorker.rejectPending())
    let (rejected, _) = await waitFor(approvalMsgs, isOutcome)
    guard case .outcome(.outcome(.completed))? = rejected else {
        Issue.record("expected completed rejection, got: \(String(describing: rejected))")
        await approvalWorker.shutdown()
        return
    }
    #expect(approvalManager.ensureCount == beforeReject)  // reject skips MCP reconnect

    #expect(approvalWorker.attach(note.path))
    _ = await waitFor(approvalMsgs, isAttachment)
    #expect(approvalWorker.submit("out2.txt에 저장해줘"))
    let (pending2, _) = await waitFor(approvalMsgs, isOutcome)
    guard case .outcome(.outcome(.approvalRequired))? = pending2 else {
        Issue.record("expected second approvalRequired, got: \(String(describing: pending2))")
        await approvalWorker.shutdown()
        return
    }
    #expect(approvalWorker.approvePending())
    let (approveFailed, approveSeen) = await waitFor(approvalMsgs, isOutcome)
    await approvalWorker.shutdown()
    guard case let .outcome(.outcome(.error(approveErr)))? = approveFailed else {
        Issue.record("expected reconnect error on approve, got: \(String(describing: approveFailed))")
        return
    }
    #expect(approveErr.contains("다시 연결하지 못했어요"))
    #expect(approveSeen.contains { if case .state(.idle) = $0 { return true }; return false })
    #expect(approveSeen.contains { if case .attachment(nil, nil) = $0 { return true }; return false })
}

@Test func workerAttachHandlesSpecialCharsAndRejectsPackageAndMissing() async throws {
    let config = try makeConfig()
    let special = config.root.appendingPathComponent("발표 [최종] & 메모 (1).txt")
    try Data("ok".utf8).write(to: special)
    let pkg = config.root.appendingPathComponent("슬라이드.key")
    try FileManager.default.createDirectory(at: pkg, withIntermediateDirectories: true)
    let (worker, messages) = worker(config, FakeManager(), ScriptedModel([]))
    worker.start()
    _ = await waitFor(messages, isState)

    #expect(worker.attach(special.path))
    let (ok, _) = await waitFor(messages, isAttachment)
    guard case let .attachment(path, nil)? = ok else { Issue.record("special not accepted"); return }
    #expect(path == special.path)

    #expect(worker.attach(pkg.path))
    let (pkgRefused, _) = await waitFor(messages, isAttachment)
    guard case let .attachment(nil, pkgMsg?)? = pkgRefused else { Issue.record("package not refused"); return }
    #expect(pkgMsg.contains("패키지 문서"))

    #expect(worker.attach(config.root.appendingPathComponent("없는파일.txt").path))
    let (missingRefused, _) = await waitFor(messages, isAttachment)
    await worker.shutdown()
    guard case let .attachment(nil, missingMsg?)? = missingRefused else { Issue.record("missing not refused"); return }
    #expect(missingMsg.contains("요청을 거부"))
}

@Test func feedbackNoticesGoToTheBridgeAsNotices() async throws {
    let config = try makeConfig()
    let messages = BlockingQueue<UIMessage>()
    let worker = AsyncRuntimeWorker(
        config, send: { messages.put($0) }, managerFactory: { _ in FakeManager() },
        modelFactory: { _, _ in ScriptedModel([]) },
        feedbackFactory: { _, emit in emit("[FEEDBACK] 안내"); return nil }, journalFactory: { _ in nil })
    worker.start()
    let (_, seen) = await waitFor(messages, isState)
    await worker.shutdown()
    #expect(seen.contains { if case .notice("[FEEDBACK] 안내") = $0 { return true }; return false })
}

@Test func approvalDisplayIsBoundedAndHasNoOpaqueContext() async throws {
    let full = String(repeating: "x", count: 200) + "SECRET-TAIL"
    let base = try await approval()
    let pending = approval(
        base, tool: "filesystem__write_file", target: "/allowed/summary.txt", operation: "overwrite",
        chars: full.count, preview: String(full.prefix(200)), truncated: true)
    let rendered = renderOutcome(.outcome(.approvalRequired(pending)))
    for part in ["[APPROVAL REQUIRED]", "filesystem__write_file", "/allowed/summary.txt", "overwrite",
                 String(repeating: "x", count: 200)] {
        #expect(rendered.contains(part))
    }
    #expect(!rendered.contains("SECRET-TAIL") && !rendered.contains(base.context.nonce))
}

@Test func outcomeRenderingKeepsTheClarificationContract() {
    let context = ClarificationContext("요약", "file_candidate", ["a", "b"], 1)
    #expect(renderOutcome(.outcome(.clarification(Clarification("선택하세요", context.options, context))))
        == "[QUESTION] 선택하세요\n  1. a\n  2. b")
    #expect(renderOutcome(.outcome(.completed(Completed("완료")))) == "[DONE] 완료")
}

@Test func displayPathEscapesControlCharactersOnly() {
    #expect(displayPath("/w/a\nb\t\"c\".txt") == "/w/a\\nb\\t\"c\".txt")
    #expect(displayPath("/w/회의록 (1).md") == "/w/회의록 (1).md")
    #expect(displayPath("/w/\u{7}\u{200B}\u{2028}x") == "/w/\\x07\\u200b\\u2028x")
}

extension BlockingQueue {
    /// Everything queued right now.
    func all() -> [Element] {
        var items: [Element] = []
        while let item = get(timeout: 0) { items.append(item) }
        return items
    }
}
