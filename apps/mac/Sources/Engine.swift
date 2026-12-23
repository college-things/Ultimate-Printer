import AppKit
import Foundation
import Observation

/// What the engine says about the machine. The window only shows this and sends commands; it decides nothing.
struct EngineState: Decodable, Equatable {
    struct Plotter: Decodable, Equatable { var connected: Bool; var homed: Bool }
    struct Phone: Decodable, Equatable { var connected: Bool; var locked: Bool?; var battery: Int?; var trouble: String? }
    struct Page: Decodable, Equatable { var height_mm: Double?; var free_rows: [Int]? }
    struct Report: Decodable, Equatable { var minutes: Double?; var strokes: Int?; var rows: [Int]?; var rest_characters: Int? }
    struct Job: Decodable, Equatable { var state: String; var percent: Int?; var error: String? }
    var stage: String
    var error: String
    var said: String
    var plotter: Plotter
    var phone: Phone
    var calibrated: Bool
    var pencil: String?
    var lift_speed: Double?
    var page: Page?
    var report: Report?
    var job: Job
    var pictures: [String: Double]
}

@MainActor @Observable
final class Engine {
    private(set) var state: EngineState?
    private(set) var pictures: [String: NSImage] = [:]
    private(set) var refusal = ""
    var watchingLive = true

    /// Another port, for trying the window out: `-port 8771` on the command line.
    private let address = URL(string: "http://127.0.0.1:\(UserDefaults.standard.integer(forKey: "port") == 0 ? 8770 : UserDefaults.standard.integer(forKey: "port"))")!
    private var loaded: [String: Double] = [:]
    private var started = false
    private var process: Process?

    /// The folder with the engine. Set another with `defaults write dev.ultimateprinter.mac folder /path`.
    private var folder: URL {
        if let path = UserDefaults.standard.string(forKey: "folder") { return URL(fileURLWithPath: path) }
        return FileManager.default.homeDirectoryForCurrentUser.appending(path: "Projects/Ultimate-Printer")
    }

    var busy: Bool { state.map { !["disconnected", "not_homed", "homed", "page", "planned"].contains($0.stage) } ?? true }

    func run() async {
        while !Task.isCancelled {
            await refresh()
            try? await Task.sleep(for: .milliseconds(state == nil ? 1000 : 500))
        }
    }

    /// The live picture, apart from the state: a slow phone must not hold up the Stop button.
    func runLive() async {
        while !Task.isCancelled {
            // Every frame costs the phone's battery, so none is asked for that nobody sees.
            let seen = UserDefaults.standard.string(forKey: "picture") != nil || NSApp.windows.contains { $0.isVisible && $0.occlusionState.contains(.visible) }
            if watchingLive, seen, state?.phone.connected == true, let image = await image("live") { pictures["live"] = image }
            try? await Task.sleep(for: .milliseconds(busy ? 400 : 2000))
        }
    }

    private func refresh() async {
        var request = URLRequest(url: address.appending(path: "state"))
        request.timeoutInterval = 4
        guard let (data, _) = try? await URLSession.shared.data(for: request) else {
            state = nil
            start()
            return
        }
        guard let new = try? JSONDecoder().decode(EngineState.self, from: data) else { return }
        if new != state { state = new }
        for (name, time) in new.pictures where loaded[name] != time {
            if let image = await image(name) { pictures[name] = image; loaded[name] = time }
        }
    }

    private func image(_ name: String) async -> NSImage? {
        var request = URLRequest(url: address.appending(path: "picture/\(name)"))
        request.timeoutInterval = 6
        guard let (data, answer) = try? await URLSession.shared.data(for: request), (answer as? HTTPURLResponse)?.statusCode == 200 else { return nil }
        return NSImage(data: data)
    }

    /// The engine outlives the window: closing it does not lose a page that is being written.
    private func start() {
        guard !started else { return }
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
        refusal = ""
        var body = more
        body["action"] = action
        guard let data = try? JSONSerialization.data(withJSONObject: body) else { return }
        Task {
            var request = URLRequest(url: address.appending(path: "do"))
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
}
