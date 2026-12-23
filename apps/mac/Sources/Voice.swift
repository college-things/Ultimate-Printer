import AVFoundation
import Observation
import UserNotifications

/// Says the news: a soft chime, then a voice, one after the other and never two at once.
@MainActor @Observable
final class Voice: NSObject, @preconcurrency AVSpeechSynthesizerDelegate {
    enum Chime: CaseIterable { case swap, again, seen, finished, trouble }
    struct Line: Equatable { var chime: Chime; var text: String; var soft: Bool; var urgent: Bool }

    /// Silent, but as long as the real thing: for trying the window without disturbing anyone.
    static let silent = UserDefaults.standard.bool(forKey: "silent")

    private(set) var saying: Line?
    @ObservationIgnored var told: ((Line, Bool) -> Void)?       // each line as it begins and ends
    private var herald = Herald()
    private var next: Line?
    private var cut = false
    private var player: AVAudioPlayer?
    private let speaker = AVSpeechSynthesizer()
    private var spoken: CheckedContinuation<Void, Never>?

    override init() {
        super.init()
        speaker.delegate = self
    }

    func hear(_ state: EngineState, at now: Double = ProcessInfo.processInfo.systemUptime, unseen: Bool = false) {
        let ran = saying != nil && !state.isRunning && state.stage != "finished"
        if let news = herald.hear(state, at: now) {
            let text = Self.tongue.say(news)
            if unseen, [.swap, .finished, .trouble].contains(Self.chime(news)) { Notices.post(text) }
            say(Line(chime: Self.chime(news), text: text, soft: news == .waiting, urgent: Self.urgent(news)))
        } else if ran, saying?.chime != .trouble {
            hush()                                              // stopped by the person: nothing more to ask for
        }
    }

    private static func chime(_ news: Herald.News) -> Chime {
        switch news {
        case .swap: .swap
        case .starting: .seen
        case .finished: .finished
        case .trouble: .trouble
        default: .again
        }
    }

    private static func urgent(_ news: Herald.News) -> Bool {
        switch news { case .swap, .starting, .finished, .trouble: true; default: false }
    }

    // MARK: Speaking

    /// News that changes everything cuts the old sentence off at the next word; anything else waits, and only the latest is kept.
    func say(_ line: Line) {
        guard saying == nil else {
            if line.urgent { hush() }
            if line.urgent || next?.urgent != true { next = line }
            return
        }
        saying = line
        Task {
            var line: Line? = line
            while let now = line {
                (saying, cut) = (now, false)
                told?(now, true)
                await perform(now)
                told?(now, false)
                line = next
                next = nil
            }
            saying = nil
        }
    }

    func hush() {
        (next, cut) = (nil, true)
        speaker.stopSpeaking(at: .word)
    }

    private func perform(_ line: Line) async {
        let sound = Self.settings.object(forKey: "sound") as? Bool ?? true, voice = Self.settings.object(forKey: "voice") as? Bool ?? true
        if sound {
            let volume: Float = line.soft ? 0.35 : 0.7
            if !Self.silent, let new = try? AVAudioPlayer(data: Tone.wave(line.chime)) {
                new.volume = volume
                new.play()
                player = new
            }
            try? await Task.sleep(for: .seconds(Tone.length(line.chime) * 0.8))
        }
        guard sound, voice, !cut else { return }
        guard !Self.silent else {
            for _ in 0..<(line.text.count / 14 * 10) where !cut { try? await Task.sleep(for: .milliseconds(100)) }
            return
        }
        let words = AVSpeechUtterance(string: line.text)
        words.voice = Self.best(Self.tongue)
        words.rate = AVSpeechUtteranceDefaultSpeechRate * 0.96
        words.volume = line.soft ? 0.55 : 1
        await withCheckedContinuation { spoken = $0; speaker.speak(words) }
    }

    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didFinish utterance: AVSpeechUtterance) { spoken?.resume(); spoken = nil }
    func speechSynthesizer(_ synthesizer: AVSpeechSynthesizer, didCancel utterance: AVSpeechUtterance) { spoken?.resume(); spoken = nil }

    // MARK: Which voice

    private static var settings: UserDefaults { Address.settings }
    static var tongue: Tongue { settings.string(forKey: "tongue").flatMap(Tongue.init) ?? .ru }

    /// The best installed voice: the finest quality, and among equals the system's own choice. Joke voices do not count.
    static func best(_ tongue: Tongue) -> AVSpeechSynthesisVoice? {
        let usual = AVSpeechSynthesisVoice(language: ["ru": "ru-RU", "uk": "uk-UA", "en": "en-US"][tongue.rawValue]!)
        let real = AVSpeechSynthesisVoice.speechVoices().filter {
            $0.language.hasPrefix(tongue.rawValue) && !$0.voiceTraits.contains(.isNoveltyVoice) && !$0.identifier.contains("eloquence")
                && !$0.identifier.contains("speech.synthesis.voice")
        }
        let finest = real.map(\.quality.rawValue).max() ?? 0
        return real.first { $0.quality.rawValue == finest && $0.identifier == usual?.identifier }
            ?? real.first { $0.quality.rawValue == finest && $0.language == usual?.language }
            ?? real.first { $0.quality.rawValue == finest } ?? usual
    }
}

/// Small bells made of a few sine waves, so there is no sound file to carry along.
enum Tone {
    private static let rate = 44_100.0
    private static func notes(_ chime: Voice.Chime) -> [(at: Double, hertz: Double, loud: Double)] {
        switch chime {
        case .swap: [(0, 659.26, 1), (0.22, 987.77, 0.9)]
        case .again: [(0, 659.26, 0.8)]
        case .seen: [(0, 783.99, 0.8), (0.12, 1046.5, 0.8)]
        case .finished: [(0, 523.25, 0.9), (0.16, 659.26, 0.9), (0.32, 783.99, 0.9), (0.48, 1046.5, 1)]
        case .trouble: [(0, 392.0, 1), (0.26, 311.13, 1)]
        }
    }

    static func length(_ chime: Voice.Chime) -> Double { notes(chime).last!.at + 1.1 }

    static func wave(_ chime: Voice.Chime) -> Data {
        let count = Int(length(chime) * rate)
        var sound = [Double](repeating: 0, count: count)
        for note in notes(chime) {
            for i in Int(note.at * rate)..<count {
                let t = Double(i) / rate - note.at
                let ring = [(1.0, 1.0, 3.6), (2.0, 0.28, 6.0), (3.01, 0.10, 9.0)].reduce(0.0) { sum, part in
                    sum + part.1 * exp(-part.2 * t) * sin(2 * .pi * note.hertz * part.0 * t)
                }
                sound[i] += 0.32 * note.loud * min(t / 0.006, 1) * ring
            }
        }
        let fade = Int(0.05 * rate)
        for i in 0..<fade { sound[count - 1 - i] *= Double(i) / Double(fade) }
        var data = Data()
        func put<T: FixedWidthInteger>(_ value: T) { withUnsafeBytes(of: value.littleEndian) { data.append(contentsOf: $0) } }
        data.append(contentsOf: "RIFF".utf8); put(UInt32(36 + count * 2)); data.append(contentsOf: "WAVEfmt ".utf8)
        put(UInt32(16)); put(UInt16(1)); put(UInt16(1)); put(UInt32(rate)); put(UInt32(rate) * 2); put(UInt16(2)); put(UInt16(16))
        data.append(contentsOf: "data".utf8); put(UInt32(count * 2))
        for value in sound { put(Int16(max(-1, min(1, value)) * 32_000)) }
        return data
    }
}

/// A notice from the system when nobody can see the window. The question whether that is allowed is only asked by a button.
@MainActor
enum Notices {
    enum Leave { case allowed, refused, notAsked }

    static func leave() async -> Leave {
        switch await UNUserNotificationCenter.current().notificationSettings().authorizationStatus {
        case .authorized, .provisional: .allowed
        case .notDetermined: .notAsked
        default: .refused
        }
    }

    static func ask() async -> Leave {
        _ = try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert])
        return await leave()
    }

    static func post(_ text: String) {
        Task {
            guard await leave() == .allowed else { return }
            let content = UNMutableNotificationContent()
            content.title = "Ultimate Printer"
            content.body = text
            try? await UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "page", content: content, trigger: nil))
        }
    }
}
