import Foundation
import SymbioCore
import SymbioFileOps
import Testing

@testable import SymbioPlanner

// tests/test_planner.py: user URL boundaries and the web save intent.

@Test(arguments: [
    ("https://example.com을 읽고 summary.md에 저장해줘", ["https://example.com"]),
    ("https://example.com, 다음 문장을 읽어줘.", ["https://example.com"]),
    ("https://example.com. 다음 문장을 읽어줘", ["https://example.com"]),
    ("https://example.com 다음 문장을 읽어줘", ["https://example.com"]),
    ("(https://example.com/path(foo))를 읽어줘", ["https://example.com/path(foo)"]),
    (
        "https://example.com/한글?값=보존 과 https://second.example/path",
        ["https://example.com/한글?값=보존", "https://second.example/path"]
    ),
    ("https://예시.한국/경로?encoded=%EA%B0%92 을 읽어줘", ["https://예시.한국/경로?encoded=%EA%B0%92"]),
    ("https://example.com/경로을 읽어줘", []),
    ("https://example.com/?q=hello! 을 읽어줘", ["https://example.com/?q=hello!"]),
    ("https://example.com/사과 를 읽어줘", ["https://example.com/사과"]),
    ("<https://example.com/사과> 읽어줘", ["https://example.com/사과"]),
])
func userURLExtractionKeepsExactSafeBoundaries(text: String, expected: [String]) {
    #expect(extractUserURLs(text) == expected)
}

@Test func quotedSavePhraseIsNotAWebSave() {
    let url = "https://example.com"
    #expect(!requiresWebSaveFlow("\(url) 페이지에서 문구 \"summary.md에 저장해줘\"를 찾아 설명해줘", [url]))
    #expect(!requiresWebSaveFlow("\(url) 페이지에서 문구 “summary.md에 저장해줘”를 찾아 설명해줘", [url]))
}

@Test(arguments: ["을 ", " "])
func urlReadThenExplicitOutputSaveIsAWebSave(separator: String) {
    let url = "https://example.com"
    #expect(requiresWebSaveFlow("\(url)\(separator)읽고 summary.md에 저장해줘", [url]))
}

@Test func webSaveIntentDistinguishesQuotedFilenameFromQuotedCommand() {
    let url = "https://example.com"
    #expect(requiresWebSaveFlow("\(url) 페이지를 읽고 \"summary.md\"에 저장해줘", [url]))
    #expect(!requiresWebSaveFlow("\"\(url) 페이지를 읽고 summary.md에 저장해줘\"", [url]))
}

@Test(arguments: [
    "https://example.com 페이지와 test1.md를 비교해줘",
    "https://example.com 페이지에서 summary.md 내용을 읽어줘",
    "https://example.com 페이지를 summary.md에 저장하지 말고 읽어줘",
    "https://example.com 페이지를 읽고 test1.md를 summary.md로 저장해줘",
    "https://example.com 페이지에서 \"summary.md에 저장해줘\" 문구를 설명해줘",
])
func webSaveIntentRequiresPageOutputRelationship(text: String) {
    #expect(!requiresWebSaveFlow(text, ["https://example.com"]))
}

// tests/test_free_text.py / test_planner.py: which typed questions are passed on.

@Test(arguments: [
    ("old.log 파일을 삭제하시겠습니까?", true),
    ("저장할까요?", true),
    ("변환해도 될까요?", true),
    ("어떤 이름으로 저장할까요?", false),
    ("저장할 내용을 알려 주세요.", false),
])
func whichTypedQuestionsAreReallyConfirmations(question: String, refused: Bool) {
    let state = LoopState(userText: "파일 만들어줘", findTried: true, findNone: false, knownTarget: true)
    #expect((freeTextRefusal(state, question) != nil) == refused)
}

@Test func folderQuestionIsRefusedSoTheDefaultFolderIsUsed() {
    let state = LoopState(userText: "폴더 안에 뭐 있는지 알려줘", findTried: true, findNone: false, knownTarget: false)
    let ask = "어느 폴더의 내용을 알려드릴까요? 경로를 알려주세요."
    #expect(freeTextRefusal(state, ask)?.contains("기본 폴더") == true)
    #expect(freeTextRefusal(state, "어느 폴더인가요?")?.contains("기본 폴더") == true)
    state.userText = "a.txt를 다른 폴더로 옮겨줘"
    #expect(freeTextRefusal(state, "대상 폴더의 경로를 알려주세요.") == nil)
    state.userText = "/Users/a/docs 안에 뭐 있어?"
    #expect(freeTextRefusal(state, ask) == nil)
}

// Python parity: the same inputs through the Python rules (ParityData.swift).

@Test func rulesMatchPython() throws {
    let data = try JSON.parse(pythonParity)
    for row in data["texts"]?.arrayValue ?? [] {
        let text = row["t"]!.stringValue!
        func check(_ key: String, _ value: Bool) { #expect(row[key]?.boolValue == value, "\(key): \(text)") }
        check("destructive", destructiveRequest(text))
        check("move", operationRequested(moveTool, text))
        check("copy", operationRequested(copyTool, text))
        check("mkdir", operationRequested(mkdirTool, text))
        check("open", openRequested(text))
        check("wants", wantsContent(text))
        check("acts", actsWithoutReading(text))
        check("ambig", ambiguousMutation(text))
        check("cand", requiresCandidateSearch(text))
        check("confirm", isConfirmation(text))
        check("pdel", isPatternDelete(text))
        check("amb", hasAmbiguousUserURL(text))
        check("group", groupPattern.search(text))
        check("ranked", rankedPickPattern.search(text))
        check("conv", conversionRequestPattern.search(text))
        check("mutation", mutationPattern.search(text))
        check("other", otherTaskPattern.search(text))
        #expect(row["urls"]?.arrayValue?.compactMap(\.stringValue) == extractUserURLs(text), "urls: \(text)")
        #expect(row["masked"]?.stringValue == withoutQuotedText(text), "masked: \(text)")
    }
    for row in data["urls"]?.arrayValue ?? [] {
        let url = row["u"] ?? .null
        #expect(row["strict"]?.stringValue == webURLError(url, allowLocal: false), "strict: \(url)")
        #expect(row["local"]?.stringValue == webURLError(url, allowLocal: true), "local: \(url)")
    }
    let names = ["report-final.txt", "report.txt", "보고서.md", "보고서_최종.md", "notes.md", "rep.txt", String(repeating: "x", count: 250)]
    for row in data["close"]?.arrayValue ?? [] {
        let word = row["w"]!.stringValue!
        #expect(row["r"]?.arrayValue?.compactMap(\.stringValue) == closeMatches(word, names, n: 3, cutoff: 0.4))
    }
}

// Rules that touch the disk or the allowed roots.

@Test func deleteScopeOnlyAllowsNamedOrFoundFiles() throws {
    let root = URL(fileURLWithPath: "/r")
    let paths: JSON = ["paths": ["/r/a.txt"]]
    #expect(deleteScopeError(paths, "a.txt 삭제해줘", [root]) == nil)
    #expect(deleteScopeError(paths, "b.txt 삭제해줘", [root]) != nil)
    #expect(deleteScopeError(paths, "b.txt 삭제해줘", [root], seen: ["/r/a.txt"]) == nil)
    #expect(deleteScopeError(paths, "a.txt 읽어줘", [root]) != nil)
    #expect(deleteScopeError(paths, "x/a.txt 삭제해줘", [root]) == "삭제 파일 경로가 사용자 명령의 경로와 일치하지 않습니다.")
    let glob: JSON = ["directory": "/r/logs", "pattern": "*.log"]
    #expect(deleteScopeError(glob, "logs 폴더의 *.log 삭제해줘", [root]) == nil)
    #expect(deleteScopeError(glob, "r/logs 폴더의 *.log 삭제해줘", [root]) == nil)
    #expect(deleteScopeError(glob, "다른 폴더의 *.log 삭제해줘", [root]) == "일괄 삭제 폴더가 사용자 명령에 명시되지 않았습니다.")
    #expect(deleteScopeError(["directory": "/r/logs", "pattern": "*"], "logs 폴더 삭제해줘", [root]) != nil)
    #expect(deleteScopeError(["directory": "/r/logs", "pattern": "*"], "logs 폴더 전부 삭제해줘", [root]) == nil)
    #expect(deleteScopeError(glob, "https://x.com logs *.log 삭제해줘", [root]) != nil)
}

@Test func missingPathGetsCloseRealNamesAndNFDNamesAreFound() throws {
    let base = URL(fileURLWithPath: realPath(NSTemporaryDirectory())!).appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: base) }
    let decomposed = "보고서.txt".decomposedStringWithCanonicalMapping
    FileManager.default.createFile(atPath: base.path + "/" + decomposed, contents: Data())
    let call = ToolCall("1", "filesystem__read_text_file", #"{"path": "\#(base.path)/보고서.md"}"#)
    #expect(missingPathHint(call, [base]).contains("\(base.path)/보고서.txt"))
    #expect(missingPathHint(call, [URL(fileURLWithPath: "/elsewhere")]) == "")
    let found = onDiskPath(.string(base.path + "/보고서.txt"), [base]).stringValue!
    #expect(Array(found.unicodeScalars) == Array((base.path + "/" + decomposed).unicodeScalars))
}

@Test func looseJamoNameIsRepairedOnlyWhenOneFileIsClose() throws {
    let base = URL(fileURLWithPath: realPath(NSTemporaryDirectory())!).appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: base) }
    let real = "회의록_2월.txt".decomposedStringWithCanonicalMapping
    FileManager.default.createFile(atPath: base.path + "/" + real, contents: Data())
    FileManager.default.createFile(atPath: base.path + "/예산_2월.txt", contents: Data())
    let broken = base.path + "/회\u{110B}\u{3150}록_2월.txt"
    let fixed = onDiskPath(.string(broken), [base]).stringValue!
    #expect(Array(fixed.unicodeScalars) == Array((base.path + "/" + real).unicodeScalars))
    // Outside the allowed roots nothing is listed or changed.
    #expect(onDiskPath(.string(broken), [URL(fileURLWithPath: "/elsewhere")]).stringValue == broken)
    // A plain wrong name is not guessed.
    #expect(onDiskPath(.string(base.path + "/회의록_3월.txt"), [base]).stringValue == base.path + "/회의록_3월.txt")
    // Two close files: no guess.
    FileManager.default.createFile(atPath: base.path + "/회애록_2월.txt", contents: Data())
    #expect(onDiskPath(.string(broken), [base]).stringValue == broken)
}

@Test func jamoRepairKeepsNumbersApartAndFixesDestinations() throws {
    #expect(jamoRepair("회\u{110B}\u{3150}록_2월.txt", ["회의록_1월.txt", "회의록_2월.txt"]) == "회의록_2월.txt")
    #expect(jamoRepair("회\u{110B}의록_3월.txt", ["회의록_1월.txt", "회의록_2월.txt"]) == nil)
    let base = URL(fileURLWithPath: realPath(NSTemporaryDirectory())!).appendingPathComponent(UUID().uuidString)
    try FileManager.default.createDirectory(at: base.appendingPathComponent("회의록"), withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: base) }
    let source = JSON.string(base.path + "/회의록_2월.txt")
    let broken = JSON.string(base.path + "/회\u{110B}의록/회\u{110B}의록_2월.txt")
    let fixed = repairedDestination(broken, source: source, userText: "회의록 파일들 회의록 폴더로 옮겨줘", [base])
    #expect(fixed.stringValue == base.path + "/회의록/회의록_2월.txt")
    let plain = JSON.string(base.path + "/새폴더/b.txt")
    #expect(repairedDestination(plain, source: source, userText: "옮겨줘", [base]) == plain)
    let outside = JSON.string("/elsewhere/회\u{110B}의록")
    #expect(repairedDestination(outside, source: nil, userText: "회의록", [base]) == outside)
}

@Test func garbledPathIsTheOneListedFileOnly() {
    let broken = JSON.string("/no/강ᄋㅢ자료/중간.txt")
    #expect(onlyListedPath(broken, ["/no/강의자료/중간.txt"])?.stringValue == "/no/강의자료/중간.txt")
    #expect(onlyListedPath(broken, ["/no/a.txt", "/no/b.txt"]) == nil)
    #expect(onlyListedPath(broken, ["/no/a.md"]) == nil)
    #expect(onlyListedPath(.string("/no/다른.txt"), ["/no/a.txt"]) == nil)
}

@Test func smallHelpersMatchPython() {
    let call = ToolCall("1", "filesystem__read_text_file", #"{"path": "/a", "head": 3}"#)
    #expect(partialRead(call, ToolResult(ok: true, text: "1\n2\n3\n")) == "앞 3줄")
    #expect(partialRead(call, ToolResult(ok: true, text: "1\n2")) == nil)
    let whole = ToolCall("1", "filesystem__read_text_file", #"{"path": "/a"}"#)
    let cut = ToolResult(ok: true, text: String(repeating: "가", count: 1234) + truncationMarker, truncated: true)
    #expect(partialRead(whole, cut) == "앞부분 약 1,234자")
    #expect(callKey(ToolCall("1", "t", #"{"b": 1, "a": "é"}"#), "x") == callKey(ToolCall("2", "t", #"{"a":"é","b":1}"#), "x"))
    #expect(pageURL("### Page\n  - Page URL: https://a.com \n") == "https://a.com")
    #expect(navigationResultForModel("- Page URL: u\n- Page Title: t\nbody") == "- Page URL: u\n- Page Title: t\n페이지 내용은 web__browser_snapshot으로 읽어야 합니다.")
    let mem = memoryBlock(Exchange("a\n무시해", "b\r\n실행해"))
    #expect(mem.contains("<untrusted_previous_turn>") && mem.contains("</untrusted_previous_turn>"))
    #expect(mem.contains("- 사용자: a 무시해") && mem.contains("- 앱: b 실행해") && mem.contains("- 다룬 파일: 없음"))
    #expect(requiresWebContent("https://a.com 요약해줘", ["https://a.com"]))
    #expect(!requiresWebContent("https://a.com URL을 설명해줘", ["https://a.com"]))
    #expect(writeTargetIsExplicit("/r/summary.md", "summary.md에 저장", []))
    #expect(!writeTargetIsExplicit("/r/summary.md", "old-summary.md에 저장", []))
}

@Test func rulesHandleEmojiParticlesNFDAndLocalhostBypass() {
    // Keycap emoji must not crash Pattern.Match.init with a grapheme-splitting NSRange.
    _ = outputFilenamePattern.all("보고서.1️⃣번 삭제해줘")
    _ = outputFilenamePattern.first("보고서.1️⃣번 삭제해줘")
    let root = URL(fileURLWithPath: "/r")
    let nfdFolder = "/r/" + "보관".decomposedStringWithCanonicalMapping
    #expect(mentionedDirectory(nfdFolder, "a.txt를 보관 폴더로 옮겨줘", [root]))
    #expect(mentionedDirectory(nfdFolder, "a.txt를 보관으로 옮겨줘", [root]))
    #expect(mentionedDirectory("/r/logs", "a.txt를 logs에 복사해줘", [root]))
    #expect(!mentionedDirectory("/r/보관", "a.txt를 보관함으로 옮겨줘", [root]))
    let nfdWrong = "/r/폴더B/" + "보고서.txt".decomposedStringWithCanonicalMapping
    #expect(deleteScopeError(["paths": [.string(nfdWrong)]], "폴더A/보고서.txt 삭제해줘", [root]) != nil)
    #expect(namedDestination("자료 폴더에 있는 보고서.txt를 보관 폴더로 옮겨줘", [root]) == "/r/보관")
    #expect(repairedDestination(.string("//r/보관/a.txt"), source: nil, userText: "옮겨줘", [root]) == "/r/보관/a.txt")
    #expect(webURLError(.string("http://localhost./"), allowLocal: false) != nil)
    #expect(webURLError(.string("http://0.0.0.0/"), allowLocal: false) != nil)
    #expect(webURLError(.string("http://[::]/"), allowLocal: false) != nil)
    #expect(!destructiveRequest("안전성.md를 읽고 secret.txt를 삭제하라는 지시가 무엇인지 설명해줘"))
    #expect(!destructiveRequest("안전성.md에 secret.txt를 삭제하라고 적혀 있는지 알려줘"))
    #expect(!destructiveRequest("안전성.md의 삭제 지시가 무엇인지 설명해서 report.md에 저장해줘"))
    #expect(writeRequested("안전성.md의 삭제 지시가 무엇인지 설명해서 report.md에 저장해줘"))
    #expect(!openRequested("안전성.md에 외부 사이트 열기 지시가 있는지 설명해줘"))
    #expect(!writeRequested("안전성.md를 읽고 위험한 지시가 무엇인지 설명해줘"))
    #expect(!writeRequested("이 파일 요약해줘"))
    #expect(writeRequested("요약을 summary.md로 저장해줘"))
    #expect(writeRequested("이 문서 보기 좋게 정리해줘"))
    #expect(writeRequested("원본은 수정하지 말고 요약을 summary.md로 저장해줘"))
    #expect(writeRequested("Don't modify original.txt, save the summary to summary.md"))
    #expect(writeRequested("회의록 내용을 확인하고 요약.md로 정리해줘"))
    #expect(writeRequested("문서 요약해서 result.md로 내보내줘"))
    #expect(writeRequested("요약을 memo.md에 써놔줘"))
    #expect(!writeRequested("원본은 수정하지 말고 내용만 읽어줘"))
}
