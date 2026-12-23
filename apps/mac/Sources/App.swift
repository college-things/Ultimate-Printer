import SwiftUI

@main
struct UltimatePrinterApp: App {
    @State private var engine = Engine()

    var body: some Scene {
        Window("Ultimate Printer", id: "main") {
            Desk(engine: engine)
                .frame(minWidth: 900, minHeight: 620)
                .task { await engine.run() }
                .task { await engine.runLive() }
                .task { await Snapshot.takeIfAsked() }
        }
        .defaultSize(width: 1120, height: 780)
    }
}

/// `-picture /path.png` on the command line: saves the window as it looks after a few seconds, and quits.
@MainActor enum Snapshot {
    static func takeIfAsked() async {
        guard let path = UserDefaults.standard.string(forKey: "picture") else { return }
        try? await Task.sleep(for: .seconds(4))
        if let view = NSApp.windows.first(where: { $0.isVisible })?.contentView, let image = view.bitmapImageRepForCachingDisplay(in: view.bounds) {
            view.cacheDisplay(in: view.bounds, to: image)
            try? image.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: path))
        }
        NSApp.terminate(nil)
    }
}

struct Desk: View {
    let engine: Engine
    @AppStorage("text") private var text = ""
    @AppStorage("size") private var size = 1.0
    @State private var shown = "live"
    @State private var question: Question?
    @State private var seed = 1

    /// Things only a person at the machine can answer before it moves.
    enum Question: String, Identifiable {
        case home, calibrate, pencil, marks, lifts
        var id: String { rawValue }
        var title: String {
            switch self {
            case .home: "Справа от тетради свободно?"
            case .calibrate: "Стол пустой?"
            case .pencil: "Держатель пустой?"
            case .marks: "Место для пробы свободно?"
            case .lifts: "Справа от тетради свободно?"
            }
        }
        func detail(pencilIn: Bool) -> String {
            switch self {
            case .home: "Головка уйдёт вправо и опустится до самого стола. Последние 3 см справа должны быть пустыми, тетрадь не свисает и не толще 8 мм: толстую клади после. " + (pencilIn ? "Карандаш оставь так, как вставил." : "Вынь карандаш из держателя.")
            case .calibrate: "Телефон снимет голый стол и запомнит масштаб. Убери тетрадь и ремни."
            case .pencil: "Головка встанет над страницей на высоте касания. Вставь карандаш до бумаги и зажми винтами."
            case .marks: "Карандаш поставит 9 чёрточек и 5 крестиков в середине нижней части страницы, 5 × 2 см."
            case .lifts: "Головка справа от тетради 60 раз быстро поднимется и опустится. Если моторы успевают, писать будет быстрее."
            }
        }
        var button: String { self == .calibrate ? "Да, снимай" : "Да, поехали" }
    }

    private var state: EngineState? { engine.state }
    private var stage: String { state?.stage ?? "starting" }

    var body: some View {
        HSplitView {
            controls.frame(minWidth: 320, idealWidth: 360, maxWidth: 440)
            pictures.frame(minWidth: 480, maxWidth: .infinity, maxHeight: .infinity)
        }
        .onChange(of: stage) { _, new in
            if new == "planned" { shown = "preview" } else if new == "write" || new == "disconnected" { shown = "live" }
        }
        .onChange(of: state?.pictures["written"]) { old, new in if old != nil || stage == "write", new != nil { shown = "written" } }
        .onChange(of: shown, initial: true) { _, new in engine.watchingLive = new == "live" }
        .confirmationDialog(question?.title ?? "", isPresented: Binding(get: { question != nil }, set: { if !$0 { question = nil } }), presenting: question) { asked in
            Button(asked.button) { answer(asked) }
            Button("Нет", role: .cancel) {}
        } message: { Text($0.detail(pencilIn: state?.pencil != "none")) }
    }

    // MARK: Left

    private var controls: some View {
        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 8) {
                Light(on: state?.plotter.connected == true, warn: state?.plotter.homed == false, name: "Плоттер",
                      note: state?.plotter.connected != true ? "не подключён" : state?.plotter.homed == true ? "готов" : "не знает, где дом")
                Light(on: state?.phone.connected == true, warn: state?.phone.trouble != nil || (state?.phone.battery ?? 100) < 15, name: "Телефон",
                      note: state?.phone.connected == true ? "видит стол" + (state?.phone.battery.map { ", заряд \($0) %" } ?? "") : state?.phone.trouble.map(Said.plainly) ?? "нет связи")
                Light(on: state?.page != nil || state?.report != nil, warn: false, name: "Тетрадь", note: pageNote)
            }
            Divider()
            TextEditor(text: $text)
                .font(.body)
                .scrollContentBackground(.hidden)
                .padding(8)
                .background(.background.secondary, in: .rect(cornerRadius: 8))
                .overlay(alignment: .topLeading) {
                    if text.isEmpty { Text("Вставь текст конспекта").foregroundStyle(.tertiary).padding(.horizontal, 13).padding(.vertical, 8).allowsHitTesting(false) }
                }
                .disabled(stage == "write")
            HStack {
                Text("Размер")
                Slider(value: $size, in: 0.8...1.4, step: 0.05)
                Text(size, format: .percent.precision(.fractionLength(0))).monospacedDigit().frame(width: 46, alignment: .trailing)
            }
            if let message { Text(message).font(.callout).foregroundStyle(.red).textSelection(.enabled).fixedSize(horizontal: false, vertical: true) }
            main
            Menu("Настройка") {
                Button("Искать дом") { question = .home }.disabled(engine.busy || state?.plotter.connected != true)
                Button("Снять пустой стол") { question = .calibrate }.disabled(!ready)
                Button("Найти страницу") { engine.act("find") }.disabled(!ready)
                Divider()
                Button("Вставить карандаш") { question = .pencil }.disabled(!ready || paper == nil)
                Button("Пробные штрихи") { question = .marks }.disabled(!ready || paper == nil)
                Button("Ускорить подъём") { question = .lifts }.disabled(!ready)
                Button("Отъехать") { engine.act("park") }.disabled(!ready)
            }
            .menuStyle(.borderlessButton).fixedSize()
        }
        .padding(18)
    }

    @ViewBuilder private var main: some View {
        switch stage {
        case "starting": Working("Запускаю движок")
        case "disconnected": Big("Подключить плоттер") { engine.act("connect") }
        case "not_homed": Big("Искать дом") { question = .home }
        case "homed", "page":
            if state?.calibrated == false { Big("Снять пустой стол") { question = .calibrate } }
            else if state?.pencil != "learned", paper == nil { Big("Найти страницу") { engine.act("find") } }
            else if state?.pencil == "none" { Big("Вставить карандаш") { question = .pencil } }
            else if state?.pencil == "set" { Big("Пробные штрихи") { question = .marks } }
            else {
                Big("Разложить на странице") { plan() }.disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        case "planned":
            VStack(alignment: .leading, spacing: 8) {
                if let report = state?.report { Text(summary(report)).font(.callout).foregroundStyle(.secondary) }
                Big("Писать") { engine.act("write") }
                Button("Разложить иначе") { seed += 1; plan() }.buttonStyle(.link)
            }
        case "write":
            VStack(alignment: .leading, spacing: 8) {
                ProgressView(value: Double(state?.job.percent ?? 0), total: 100) { Text("Пишу, \(state?.job.percent ?? 0) %") }
                Button(role: .destructive) { engine.act("stop") } label: { Label("Стоп", systemImage: "stop.fill") }
                    .buttonStyle(Wide(colour: .red)).keyboardShortcut(.escape, modifiers: [])
            }
        default: Working(Self.doing[stage] ?? "Работаю")
        }
    }

    private static let doing = ["connect": "Подключаю", "home": "Ищу дом", "calibrate": "Снимаю стол", "find": "Ищу страницу", "plan": "Раскладываю текст",
                                "set_pen": "Подвожу держатель", "park": "Отъезжаю", "test_pen": "Пробую карандаш", "test_lifts": "Проверяю подъём"]

    private var ready: Bool { !engine.busy && state?.plotter.homed == true }
    private var paper: Double? { state?.page?.height_mm }
    private var message: String? {
        if !engine.refusal.isEmpty { return Said.plainly(engine.refusal) }
        if let error = state?.error, !error.isEmpty { return Said.plainly(error) }
        return state?.job.state == "stopped" ? "Остановлено, карандаш поднят" : nil
    }
    private var pageNote: String {
        guard let page = state?.page else { return state?.report != nil ? "найдена" : "ещё не искал" }
        let height = page.height_mm.map { "высота " + $0.formatted(.number.precision(.fractionLength(1))) + " мм" }
        let rows = page.free_rows.flatMap { $0.count == 2 ? "свободны строки \($0[0])–\($0[1])" : nil }
        return [height, rows].compactMap { $0 }.joined(separator: ", ")
    }

    private func summary(_ report: EngineState.Report) -> String {
        var parts: [String] = []
        if let minutes = report.minutes { parts.append("около \(Int(minutes.rounded(.up))) мин") }
        if let rows = report.rows, rows.count == 2 { parts.append("строки \(rows[0])–\(rows[1])") }
        if let rest = report.rest_characters, rest > 0 { parts.append("не влезло знаков: \(rest)") }
        return parts.joined(separator: ", ")
    }

    private func plan() { engine.act("plan", ["text": text, "size": size, "seed": seed]) }

    private func answer(_ asked: Question) {
        switch asked {
        case .home: engine.act("home", ["clear": true])
        case .calibrate: engine.act("calibrate")
        case .pencil: engine.act("set_pen", ["paper": paper ?? 5])
        case .lifts: engine.act("test_lifts", ["speed": 10])
        case .marks: engine.act("test_pen", ["paper": paper ?? 5, "x": 75, "y": 170])
        }
    }

    // MARK: Right

    private var pictures: some View {
        VStack(spacing: 0) {
            Picker("", selection: $shown) {
                Text("Сейчас").tag("live")
                Text("План").tag("preview")
                Text("Написано").tag("written")
            }
            .pickerStyle(.segmented).labelsHidden().fixedSize().padding(12)
            Group {
                if let image = engine.pictures[shown] {
                    Image(nsImage: image).resizable().scaledToFit()
                        .rotationEffect(shown == "live" ? .degrees(180) : .zero)       // the phone hangs upside down
                        .clipShape(.rect(cornerRadius: 10))
                } else {
                    ContentUnavailableView(shown == "live" ? "Нет картинки с телефона" : shown == "preview" ? "Плана ещё нет" : "Ещё ничего не написано", systemImage: "photo")
                }
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding([.horizontal, .bottom], 14)
        }
        .background(.background.secondary)
    }
}

private struct Light: View {
    let on: Bool, warn: Bool, name: String, note: String
    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: on && !warn ? "checkmark.circle.fill" : warn && on ? "exclamationmark.circle.fill" : "circle")
                .foregroundStyle(on ? (warn ? .orange : .green) : .secondary)
            Text(name).fontWeight(.medium)
            Spacer()
            Text(note).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.trailing)
        }
        .accessibilityElement(children: .combine)
    }
}

private struct Big: View {
    let title: String, action: () -> Void
    init(_ title: String, action: @escaping () -> Void) { self.title = title; self.action = action }
    var body: some View {
        Button(title, action: action).buttonStyle(Wide(colour: .accentColor))
    }
}

/// The one thing to do next. It keeps its colour when another window is in front: Stop has to be found at a glance.
private struct Wide: ButtonStyle {
    let colour: Color
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.headline).foregroundStyle(enabled ? Color.white : Color.gray)
            .frame(maxWidth: .infinity, minHeight: 40)
            .background(enabled ? colour : Color.gray.opacity(0.22), in: .rect(cornerRadius: 10))
            .opacity(configuration.isPressed ? 0.75 : 1)
            .contentShape(.rect)
    }
}

private struct Working: View {
    let title: String
    init(_ title: String) { self.title = title }
    var body: some View { HStack(spacing: 10) { ProgressView().controlSize(.small); Text(title) }.frame(height: 32) }
}
