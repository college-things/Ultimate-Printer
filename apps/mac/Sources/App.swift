import SwiftUI

@main
enum Start {
    @MainActor static func main() {
        if Studio.asked { Studio.run() } else { UltimatePrinterApp.main() }
    }
}

struct UltimatePrinterApp: App {
    @State private var engine = Engine()
    @State private var voice = Voice()

    var body: some Scene {
        Window("Ultimate Printer", id: "main") {
            Desk(engine: engine)
                .frame(minWidth: 900, minHeight: 620)
                .task { await engine.run() }
                .task { await engine.runLive() }
                .task { await listen() }
        }
        .defaultSize(width: 1120, height: 780)
        .defaultAppStorage(Address.settings)

        Settings { Preferences(voice: voice) }
            .defaultAppStorage(Address.settings)
    }

    /// Apart from the state's changes: what is said also depends on how long nothing has changed.
    private func listen() async {
        while !Task.isCancelled {
            if let state = engine.state {
                voice.hear(state, unseen: !NSApp.windows.contains { $0.isVisible && $0.occlusionState.contains(.visible) })
            }
            try? await Task.sleep(for: .milliseconds(500))
        }
    }
}

struct Preferences: View {
    let voice: Voice
    @AppStorage("sound") private var sound = true
    @AppStorage("voice") private var speaks = true
    @AppStorage("tongue") private var tongue = Tongue.ru
    @State private var leave: Notices.Leave?

    var body: some View {
        Form {
            Section {
                Toggle("Звук", isOn: $sound)
                Toggle("Голос", isOn: $speaks).disabled(!sound)
                Picker("Язык голоса", selection: $tongue) { ForEach(Tongue.allCases) { Text($0.name).tag($0) } }.disabled(!sound || !speaks)
                LabeledContent("Проверка") {
                    Button("Послушать") { voice.say(.init(chime: .swap, text: tongue.say(.swap(page: 1, of: 4)), soft: false, urgent: true)) }.disabled(!sound)
                }
            } footer: { Text(voiceNote).font(.callout).foregroundStyle(.secondary) }
            Section {
                LabeledContent("Уведомления") {
                    switch leave {
                    case .allowed: Label("Включены", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
                    case .refused: Text("Запрещены в настройках системы").foregroundStyle(.secondary)
                    case .notAsked: Button("Разрешить") { Task { leave = await Notices.ask() } }
                    case nil: ProgressView().controlSize(.small)
                    }
                }
            } footer: { Text("Приходят, только когда окна не видно: пора сменить страницу, всё написано или нужна помощь.").font(.callout).foregroundStyle(.secondary) }
        }
        .formStyle(.grouped)
        .frame(width: 460)
        .fixedSize(horizontal: false, vertical: true)
        .task { leave = await Notices.leave() }
    }

    private var voiceNote: String {
        guard let best = Voice.best(tongue) else { return "Голоса для этого языка на Mac нет." }
        return "Говорит \(best.name)." + (best.quality == .default ? " Голос лучше можно загрузить в настройках системы, раздел «Универсальный доступ»." : "")
    }
}
