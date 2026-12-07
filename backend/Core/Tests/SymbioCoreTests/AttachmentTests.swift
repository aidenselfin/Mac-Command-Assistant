import Foundation
import Testing
@testable import SymbioCore

@Test func aFileInsideTheAllowedFolderIsAcceptedWithSpacesAndHangul() throws {
    let tmp = try temporaryFolder()
    defer { try? FileManager.default.removeItem(at: tmp) }
    let roots = try testConfig(tmp).allowedDirectories
    let target = roots[0].appendingPathComponent("하위 폴더/회의 노트 (최종).md")
    try write("x", to: target)
    #expect(try checkAttachment(.string(target.path), roots: roots) == target.path)
    #expect(try checkAttachment(.string("  \(target.path)  "), roots: roots) == target.path)
}

@Test(arguments: ["outside", "link", "ancestor_link", "folder", "missing", "relative"])
func everythingElseIsRefusedBeforeACommandExists(_ kind: String) throws {
    let tmp = try temporaryFolder()
    defer { try? FileManager.default.removeItem(at: tmp) }
    let roots = try testConfig(tmp).allowedDirectories
    let root = roots[0]
    let outside = tmp.appendingPathComponent("outside")
    try write("x", to: outside.appendingPathComponent("secret.txt"))
    try write("x", to: root.appendingPathComponent("real.txt"))
    try mkdir(root.appendingPathComponent("dir"))
    let manager = FileManager.default
    try manager.createSymbolicLink(
        at: root.appendingPathComponent("inner-link.txt"), withDestinationURL: root.appendingPathComponent("real.txt"))
    try manager.createSymbolicLink(at: root.appendingPathComponent("out-link"), withDestinationURL: outside)
    let raw = [
        "outside": outside.appendingPathComponent("secret.txt").path,
        "link": root.appendingPathComponent("inner-link.txt").path,
        "ancestor_link": root.path + "/out-link/secret.txt",
        "folder": root.appendingPathComponent("dir").path,
        "missing": root.appendingPathComponent("nope.txt").path,
        "relative": "real.txt",
    ][kind]!
    let error = #expect(throws: AttachmentError.self) { try checkAttachment(.string(raw), roots: roots) }
    #expect(error?.message.contains(root.path) == true || kind == "folder")
}

@Test(arguments: [nil, "", "   ", 3] as [JSON?])
func emptyOrNonTextPathsAreRefused(_ raw: JSON?) throws {
    let tmp = try temporaryFolder()
    defer { try? FileManager.default.removeItem(at: tmp) }
    let roots = try testConfig(tmp).allowedDirectories
    #expect(throws: AttachmentError.self) { try checkAttachment(raw, roots: roots) }
}

@Test func hangulNFDPathIsAcceptedAndNormalizedToNFC() throws {
    let tmp = try temporaryFolder()
    defer { try? FileManager.default.removeItem(at: tmp) }
    let roots = try testConfig(tmp).allowedDirectories
    let nfc = roots[0].appendingPathComponent("회의록_최종본.md")
    try write("내용", to: nfc)
    let nfdPath = nfc.path.decomposedStringWithCanonicalMapping
    let checked = try checkAttachment(.string(nfdPath), roots: roots)
    #expect(checked == nfc.path.precomposedStringWithCanonicalMapping)
}

@Test func specialCharactersAndSpacesInFilenameAreAccepted() throws {
    let tmp = try temporaryFolder()
    defer { try? FileManager.default.removeItem(at: tmp) }
    let roots = try testConfig(tmp).allowedDirectories
    for name in ["보고서 [최종] #1 & (수정)!.txt", "가격 $100% + 메모, '초안'.md", "하위 폴더/a  b  c.pdf"] {
        let target = roots[0].appendingPathComponent(name)
        try write("x", to: target)
        #expect(try checkAttachment(.string(target.path), roots: roots) == target.path)
    }
}

@Test(arguments: ["문서.rtfd", "발표자료.pages", "표.numbers"])
func macOSPackageDirectoriesAreRefusedWithClearMessage(_ packageName: String) throws {
    let tmp = try temporaryFolder()
    defer { try? FileManager.default.removeItem(at: tmp) }
    let roots = try testConfig(tmp).allowedDirectories
    let pkg = roots[0].appendingPathComponent(packageName)
    try mkdir(pkg)
    try write("inside", to: pkg.appendingPathComponent("index.txt"))
    let error = #expect(throws: AttachmentError.self) { try checkAttachment(.string(pkg.path), roots: roots) }
    #expect(error?.message.contains("패키지 문서") == true)
}

@Test func multipleAllowedRootsAcceptSecondRootAndRefuseOutside() throws {
    let tmp = try temporaryFolder()
    defer { try? FileManager.default.removeItem(at: tmp) }
    let root1 = tmp.appendingPathComponent("root1")
    let root2 = tmp.appendingPathComponent("root2")
    let outside = tmp.appendingPathComponent("outside")
    try mkdir(root1); try mkdir(root2); try mkdir(outside)
    let inSecond = root2.appendingPathComponent("허용됨.txt")
    let outFile = outside.appendingPathComponent("차단됨.txt")
    try write("ok", to: inSecond); try write("no", to: outFile)
    let roots = [root1, root2]
    #expect(try checkAttachment(.string(inSecond.path), roots: roots) == inSecond.path.precomposedStringWithCanonicalMapping)
    #expect(throws: AttachmentError.self) { try checkAttachment(.string(outFile.path), roots: roots) }
}

@Test func pathTraversalAndNullByteAreRefused() throws {
    let tmp = try temporaryFolder()
    defer { try? FileManager.default.removeItem(at: tmp) }
    let roots = try testConfig(tmp).allowedDirectories
    let root = roots[0]
    try write("x", to: root.appendingPathComponent("a.txt"))
    #expect(throws: AttachmentError.self) { try checkAttachment(.string(root.path + "/../a.txt"), roots: roots) }
    #expect(throws: AttachmentError.self) { try checkAttachment(.string(root.path + "/a.txt\0.md"), roots: roots) }
}

@Test func unreadableFileIsRefusedWhenNonRoot() throws {
    guard geteuid() != 0 else { return }
    let tmp = try temporaryFolder()
    defer { try? FileManager.default.removeItem(at: tmp) }
    let roots = try testConfig(tmp).allowedDirectories
    let locked = roots[0].appendingPathComponent("잠긴파일.txt")
    try write("secret", to: locked)
    try FileManager.default.setAttributes([.posixPermissions: 0o000], ofItemAtPath: locked.path)
    defer { try? FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: locked.path) }
    let error = #expect(throws: AttachmentError.self) { try checkAttachment(.string(locked.path), roots: roots) }
    #expect(error?.message.contains("읽기 권한") == true)
}
