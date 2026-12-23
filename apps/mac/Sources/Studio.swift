import AppKit
import AVFoundation
import SceneKit
import SwiftUI

/// Tries the window without showing it, against tests/fake_engine.py on another port:
///   -pictures DIR   saves the window in every state, light and dark, and quits
///   -trace SECONDS  follows a run and prints what would be shown and said, without a sound, and quits
///   -voices DIR     saves what the voice says as sound files, and quits
/// None of them opens a window, plays a sound or starts the real engine.
@MainActor
enum Studio {
    private static let arguments = UserDefaults.standard
    static let asked = ["pictures", "trace", "voices"].contains { UserDefaults.standard.string(forKey: $0) != nil }

    static func run() {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        Task {
            if Address.isReal, arguments.string(forKey: "voices") == nil { print("give the stand-in's port: -port 8791"); exit(2) }
            if let folder = arguments.string(forKey: "pictures") { await pictures(to: URL(fileURLWithPath: folder)) }
            if let seconds = arguments.string(forKey: "trace").flatMap(Double.init) { await trace(seconds) }
            if let folder = arguments.string(forKey: "voices") { await voices(to: URL(fileURLWithPath: folder)) }
            UserDefaults.standard.removePersistentDomain(forName: "dev.ultimateprinter.mac.trial")
            exit(0)
        }
        app.run()
    }

    // MARK: Pictures

    private struct Shot {
        var name: String, scene: String, tab: Show.Tab? = nil, light = StudioLight(), size = CGSize(width: 1120, height: 780), dark = false
    }

    private static let small = CGSize(width: 900, height: 620)
    private static let shots: [Shot] = [
        Shot(name: "01-offline-disconnected", scene: "disconnected"),
        Shot(name: "02-not-homed", scene: "not_homed"),
        Shot(name: "02-not-homed-long-pen", scene: "long-pen", size: small),
        Shot(name: "03-calibrate", scene: "calibrate"),
        Shot(name: "04-find", scene: "find", size: small),
        Shot(name: "05-pencil", scene: "pencil"),
        Shot(name: "06-marks", scene: "marks"),
        Shot(name: "07-homing", scene: "homing", tab: .machine, size: small),
        Shot(name: "08-page", scene: "page", size: small, dark: true),
        Shot(name: "10-planned-all", scene: "planned"),
        Shot(name: "10-planned-all-small-dark", scene: "planned", size: small, dark: true),
        Shot(name: "11-planned-one", scene: "planned-one"),
        Shot(name: "20-write", scene: "write"),
        Shot(name: "20-write-small-dark", scene: "write", size: small, dark: true),
        Shot(name: "21-write-machine", scene: "write", tab: .machine),
        Shot(name: "21-write-machine-dark", scene: "write", tab: .machine, dark: true),
        Shot(name: "30-swap-1-straps", scene: "swap-same", light: .init(time: 2.75)),
        Shot(name: "30-swap-2-turn", scene: "swap-hand", light: .init(time: 5.1)),
        Shot(name: "30-swap-2-under", scene: "swap-hand", light: .init(time: 7.4), size: small),
        Shot(name: "30-swap-3-straps", scene: "swap-hand", light: .init(time: 10.1), dark: true),
        Shot(name: "30-swap-4-check", scene: "swap-new", light: .init(time: 12.6)),
        Shot(name: "31-swap-small-dark", scene: "swap-hand", light: .init(time: 4.9), size: small, dark: true),
        Shot(name: "32-swap-still-steps", scene: "swap-same", light: .init(still: true)),
        Shot(name: "32-swap-still-steps-small-dark", scene: "swap-same", light: .init(still: true), size: small, dark: true),
        Shot(name: "33-swap-photo-crooked", scene: "swap-crooked", tab: .live),
        Shot(name: "33-swap-full", scene: "swap-full", size: small),
        Shot(name: "33-swap-dark-room", scene: "swap-dark", tab: .live, size: small),
        Shot(name: "33-swap-empty", scene: "swap-empty", tab: .live),
        Shot(name: "33-swap-unsure", scene: "swap-unsure", size: small),
        Shot(name: "34-swap-refused", scene: "swap-refused", size: small),
        Shot(name: "34-swap-no-photo", scene: "swap-blind", size: small, dark: true),
        Shot(name: "40-look", scene: "look"),
        Shot(name: "50-starting", scene: "starting"),
        Shot(name: "50-starting-small-dark", scene: "starting", size: small, dark: true),
        Shot(name: "60-finished", scene: "finished"),
        Shot(name: "61-finished-early-small-dark", scene: "finished-early", size: small, dark: true),
        Shot(name: "70-trouble", scene: "trouble"),
    ]

    private static func pictures(to folder: URL) async {
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        let store = Address.settings
        let sentence = "Производная показывает, как быстро меняется функция. Если она положительна, функция растёт, если отрицательна, функция убывает. "
        store.set(String(repeating: sentence, count: 13), forKey: "text")
        let only = arguments.string(forKey: "only")
        for shot in shots where only.map({ shot.name.contains($0) }) ?? true {
            let engine = Engine()
            await engine.send("scene", ["name": shot.scene])
            await engine.loadLive()
            for _ in 0..<40 where !Set(engine.state?.pictures.keys.map(\.self) ?? []).isSubset(of: engine.pictures.keys) { try? await Task.sleep(for: .milliseconds(50)) }
            if shot.scene.hasPrefix("finished") { engine.pretend(pages: engine.state?.pages?.written ?? 1) }
            let view = Desk(engine: engine, tab: shot.tab).environment(\.studio, shot.light).defaultAppStorage(store).environment(\.controlActiveState, .key)
            save(view, shot.size, dark: shot.dark, to: folder.appending(path: shot.name + ".png"))
        }
        if only == nil {
            for dark in [false, true] {
                save(Preferences(voice: Voice()).defaultAppStorage(store), nil, dark: dark, to: folder.appending(path: "80-settings\(dark ? "-dark" : "").png"))
            }
            moving(to: folder.appending(path: "90-moving-view.png"))
        }
        print("pictures in \(folder.path)")
    }

    private static func save(_ view: some View, _ size: CGSize?, dark: Bool, to file: URL) {
        let host = NSHostingView(rootView: view)
        let frame = CGRect(origin: .zero, size: size ?? host.fittingSize)
        let window = NSWindow(contentRect: frame, styleMask: [.titled], backing: .buffered, defer: false)       // never put on the screen
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named: dark ? .darkAqua : .aqua)
        window.contentView = host
        host.frame = frame
        for _ in 0..<6 { host.layoutSubtreeIfNeeded(); RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.05)) }
        guard let image = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(frame.width * 2), pixelsHigh: Int(frame.height * 2), bitsPerSample: 8, samplesPerPixel: 4,
                                           hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return }
        image.size = frame.size
        window.appearance?.performAsCurrentDrawingAppearance {
            NSGraphicsContext.saveGraphicsState()
            NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: image)
            NSColor.windowBackgroundColor.setFill()
            frame.fill()
            NSGraphicsContext.restoreGraphicsState()
        }
        host.cacheDisplay(in: host.bounds, to: image)
        try? image.representation(using: .png, properties: [:])?.write(to: file)
        window.contentView = nil
    }

    /// The view that really moves, driven by hand through one loop, and what a frame of it costs.
    private static func moving(to file: URL) {
        let window = NSWindow(contentRect: CGRect(x: 0, y: 0, width: 760, height: 560), styleMask: [.titled], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named: .aqua)
        let view = MachineView(mode: .swap)
        window.contentView = view
        view.layoutSubtreeIfNeeded()
        var steps: [Int] = [], worst = 0.0, sum = 0.0
        view.onStep = { steps.append($0) }
        let frames = Int(Pose.loop * 60)
        for _ in 0..<frames {
            let start = ProcessInfo.processInfo.systemUptime
            view.move(by: 1.0 / 60)
            let spent = ProcessInfo.processInfo.systemUptime - start
            (worst, sum) = (max(worst, spent), sum + spent)
        }
        for _ in 0..<310 { view.move(by: 1.0 / 60) }
        try? view.snapshot().tiffRepresentation.flatMap(NSBitmapImageRep.init)?.representation(using: .png, properties: [:])?.write(to: file)
        print("steps \(steps), a frame's shape takes \(String(format: "%.2f ms, at worst %.2f ms", sum / Double(frames) * 1000, worst * 1000))")
        view.rest()
    }

    // MARK: A run, followed

    private static func trace(_ seconds: Double) async {
        let engine = Engine(), voice = Voice()
        let start = ProcessInfo.processInfo.systemUptime
        func say(_ text: String) { print(String(format: "%7.1f  %@", ProcessInfo.processInfo.systemUptime - start, text)); fflush(stdout) }
        voice.told = { line, begins in say(begins ? "  voice [\(line.chime)\(line.soft ? ", soft" : "")] \(line.text)" : "  voice ends") }
        var before = ""
        while ProcessInfo.processInfo.systemUptime - start < seconds {
            await engine.refresh()
            if let state = engine.state {
                let now = "\(state.stage) \(state.swap?.sees ?? "")"
                if now != before { say("\(now) page \(state.pages?.now ?? 0)/\(state.pages?.total ?? 0) sheets \(engine.sheets.count) rest \(engine.rest.count)"); before = now }
                voice.hear(state)
                if state.stage == "finished", voice.saying == nil { break }
            } else if before != "nobody" { say("nobody answers"); before = "nobody" }
            try? await Task.sleep(for: .milliseconds(200))
        }
        say("end: sheets \(engine.sheets.count), took \(engine.took.map { String(format: "%.0f s", $0) } ?? "unknown")")
    }

    // MARK: The voice

    private static func voices(to folder: URL) async {
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        for chime in Voice.Chime.allCases { try? Tone.wave(chime).write(to: folder.appending(path: "chime-\(chime).wav")) }
        let news: [(String, Herald.News)] = [("swap", .swap(page: 1, of: 4)), ("hand", .hand), ("same", .same), ("starting", .starting), ("finished", .finished(pages: 4))]
        for tongue in Tongue.allCases {
            let best = Voice.best(tongue)
            print(tongue.rawValue, best?.name ?? "no voice", "quality", best?.quality.rawValue ?? 0, best?.identifier ?? "")
            for (name, news) in news {
                let speaker = AVSpeechSynthesizer(), words = AVSpeechUtterance(string: tongue.say(news))
                words.voice = best
                let file = Recording(folder.appending(path: "\(tongue.rawValue)-\(name).caf"))
                speaker.write(words) { file.take($0) }
                for _ in 0..<100 where !file.done { try? await Task.sleep(for: .milliseconds(100)) }
                print("  \(name): \(file.done ? String(format: "%.1f s", file.seconds) : "nothing came")")
            }
        }
    }
}

/// Collects the synthesizer's pieces into a file; they come on a thread of its own.
private final class Recording: @unchecked Sendable {
    private let place: URL
    private var file: AVAudioFile?
    private(set) var seconds = 0.0
    private(set) var done = false

    init(_ place: URL) { self.place = place }

    func take(_ piece: AVAudioBuffer) {
        guard let sound = piece as? AVAudioPCMBuffer, sound.frameLength > 0 else { done = true; return }
        if file == nil { file = try? AVAudioFile(forWriting: place, settings: sound.format.settings, commonFormat: sound.format.commonFormat, interleaved: sound.format.isInterleaved) }
        try? file?.write(from: sound)
        seconds += Double(sound.frameLength) / sound.format.sampleRate
    }
}
