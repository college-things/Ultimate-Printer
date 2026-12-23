import AppKit
import Foundation
import ImageIO
import Observation

/// What the engine says about the machine. The window only shows this and sends commands; it decides nothing.
struct EngineState: Decodable, Equatable, Sendable {
    struct Plotter: Decodable, Equatable, Sendable { var connected: Bool; var homed: Bool }
    struct Phone: Decodable, Equatable, Sendable { var connected: Bool; var locked: Bool?; var battery: Int?; var trouble: String? }
    struct Page: Decodable, Equatable, Sendable { var height_mm: Double?; var free_rows: [Int]? }
    struct Report: Decodable, Equatable, Sendable { var minutes: Double?; var strokes: Int?; var rows: [Int]?; var rest_characters: Int? }
    struct Job: Decodable, Equatable, Sendable { var state: String; var percent: Int?; var error: String? }
    /// A run over many pages. `total` is an estimate until the last one; `rest_text` is there while a page is waited for.
    struct Pages: Decodable, Equatable, Sendable {
        var now: Int?, total: Int?, written: Int?, rest_characters: Int?
        var minutes_left: Double?
        var rest_text: String?
    }
    /// What the camera sees while a page is waited for.
    struct Swap: Decodable, Equatable, Sendable {
        var sees: String?
        var steady: Int?, steady_needed: Int?
        var ready_in: Double?
        var hint: String?
    }
    var stage: String
    var error: String
    var said: String
    var plotter: Plotter
    var phone: Phone
    var calibrated: Bool
    var pencil: String?
    var lift_speed: Double?
    /// The pen in the holder reaches too low to find the Z switch with it.
    var long_pen: Bool?
    var page: Page?
    var report: Report?
    var job: Job
    var pictures: [String: Double]
    var pages: Pages?
    var swap: Swap?

    /// The machine stands still for a person's hands.
    static let waiting: Set = ["swap", "look", "starting"]
    static let idle: Set = ["disconnected", "not_homed", "homed", "page", "planned", "finished"]
    var isWaiting: Bool { Self.waiting.contains(stage) }
    var isRunning: Bool { stage == "write" || isWaiting }
}

/// Where the engine is. Another one, to try the window out: `-port 8791` on the command line, or
/// ULTIMATE_PRINTER_ENGINE=http://127.0.0.1:8791 in the environment. Then the window never starts the real engine and
/// keeps its settings apart from the owner's.
enum Address {
    static let real = URL(string: "http://127.0.0.1:8770")!
    static let engine: URL = {
        if let given = ProcessInfo.processInfo.environment["ULTIMATE_PRINTER_ENGINE"], let url = URL(string: given), url.host != nil { return url }
        let port = UserDefaults.standard.integer(forKey: "port")
        return port == 0 ? real : URL(string: "http://127.0.0.1:\(port)")!
    }()
    static let isReal = engine.port == real.port
    nonisolated(unsafe) static let settings = isReal ? UserDefaults.standard : UserDefaults(suiteName: "dev.ultimateprinter.mac.trial")!
}

@MainActor @Observable
final class Engine {
    private(set) var state: EngineState?
    private(set) var pictures: [String: NSImage] = [:]
    private(set) var refusal = ""
    private(set) var sheets: [Int: NSImage] = [:]         // photos of the pages of this run, as they were finished
    private(set) var rest = ""                            // text a run has left over; kept here when the engine lets go of it
    private(set) var began: Date?                         // of the run, if the window saw it begin
    private(set) var took: TimeInterval?
    var watchingLive = true

    private var loaded: [String: Double] = [:]
    private var loading: Set<String> = []
    private var started = false
    private var process: Process?

    /// The folder with the engine. Set another with `defaults write dev.ultimateprinter.mac folder /path`.
    private var folder: URL {
        if let path = UserDefaults.standard.string(forKey: "folder") { return URL(fileURLWithPath: path) }
        return FileManager.default.homeDirectoryForCurrentUser.appending(path: "Projects/Ultimate-Printer")
    }

    var busy: Bool { state.map { !EngineState.idle.contains($0.stage) } ?? true }

    func run() async {
        while !Task.isCancelled {
            await refresh()
            try? await Task.sleep(for: .milliseconds(state == nil ? 1000 : 500))
        }
    }

    /// The live picture, apart from the state: a slow phone must not hold up the Stop button.
    func runLive() async {
        while !Task.isCancelled {
            // Every frame costs the phone's battery, so none is asked for that nobody sees; and while a page is waited
            // for the engine takes photos of its own, which a stream would hold up.
            let seen = NSApp.windows.contains { $0.isVisible && $0.occlusionState.contains(.visible) }
            if watchingLive, seen, state?.phone.connected == true, state?.isWaiting != true { await loadLive() }
            try? await Task.sleep(for: .milliseconds(busy ? 400 : 2000))
        }
    }

    func loadLive() async {
        if let image = await image("live") { pictures["live"] = image }
    }

    func refresh() async {
        var request = URLRequest(url: Address.engine.appending(path: "state"))
        request.timeoutInterval = 4
        guard let (data, _) = try? await URLSession.shared.data(for: request) else {
            state = nil
            start()
            return
        }
        guard let new = try? JSONDecoder().decode(EngineState.self, from: data) else { return }
        guard new != state else { return }
        follow(from: state, to: new)
        state = new
        for (name, time) in new.pictures where loaded[name] != time && !loading.contains(name) { load(name, time) }
    }

    /// Pictures come in beside the state: a big photo must not hold up the countdown.
    private func load(_ name: String, _ time: Double) {
        loading.insert(name)
        Task {
            if let image = await image(name) { pictures[name] = image; loaded[name] = time }
            loading.remove(name)
        }
    }

    /// Remembers of a run what the engine forgets.
    private func follow(from old: EngineState?, to new: EngineState) {
        if new.stage == "write", old?.isRunning != true {
            (sheets, rest, took) = ([:], "", nil)
            began = old == nil ? nil : .now
        }
        if new.stage == "finished" {
            rest = new.pages?.rest_text ?? ""
            if old?.isRunning == true, let began { took = Date.now.timeIntervalSince(began) }
        } else if let left = new.pages?.rest_text, !left.isEmpty { rest = left }
        if new.stage == "planned" { rest = "" }
        if let done = new.pages?.written, done > 0, sheets[done] == nil {
            Task { if let image = await image("written") { sheets[done] = image } }
        }
    }

    /// A run that ended long before the window looked, for pictures of it.
    func pretend(pages: Int) {
        guard let photo = pictures["written"] else { return }
        for page in 1...pages { sheets[page] = photo }
        took = Double(pages) * 1110
    }

    private func image(_ name: String) async -> NSImage? {
        var request = URLRequest(url: Address.engine.appending(path: "picture/\(name)"))
        request.timeoutInterval = 6
        guard let (data, answer) = try? await URLSession.shared.data(for: request), (answer as? HTTPURLResponse)?.statusCode == 200,
              let small = await Self.decoded(data) else { return nil }
        return NSImage(cgImage: small, size: NSSize(width: small.width, height: small.height))
    }

    /// Off the main thread and no larger than a window can show: the photos have twelve million dots.
    @concurrent nonisolated private static func decoded(_ data: Data) async -> CGImage? {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil) else { return nil }
        return CGImageSourceCreateThumbnailAtIndex(source, 0, [
            kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceCreateThumbnailWithTransform: true, kCGImageSourceThumbnailMaxPixelSize: 2400] as CFDictionary)
    }

    /// The engine outlives the window: closing it does not lose a page that is being written.
    private func start() {
        guard !started, Address.isReal else { return }
        started = true
        let python = folder.appending(path: ".venv/bin/python")
        guard FileManager.default.isExecutableFile(atPath: python.path) else {
            refusal = "Не нашёл движок в \(folder.path)"
            return
        }
        let process = Process()
        process.executableURL = python
        process.arguments = ["-m", "writemachine.engine"]
        process.currentDirectoryURL = folder
        var environment = ProcessInfo.processInfo.environment
        environment["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (environment["PATH"] ?? "/usr/bin:/bin")   // adb
        process.environment = environment
        process.standardOutput = FileHandle.nullDevice
        process.standardError = FileHandle.nullDevice
        do { try process.run(); self.process = process } catch { refusal = "Движок не запустился: \(error.localizedDescription)" }
    }

    func act(_ action: String, _ more: [String: Any] = [:]) {
        Task { await send(action, more) }
    }

    func send(_ action: String, _ more: [String: Any] = [:]) async {
        refusal = ""
        var body = more
        body["action"] = action
        guard let data = try? JSONSerialization.data(withJSONObject: body) else { return }
        var request = URLRequest(url: Address.engine.appending(path: "do"))
        request.httpMethod = "POST"
        request.httpBody = data
        request.timeoutInterval = 8
        do {
            let (said, answer) = try await URLSession.shared.data(for: request)
            if (answer as? HTTPURLResponse)?.statusCode != 200 {
                refusal = (try? JSONDecoder().decode([String: String].self, from: said))?["error"] ?? "Движок отказал"
            }
        } catch { refusal = "Движок не отвечает" }
        await refresh()
    }
}
