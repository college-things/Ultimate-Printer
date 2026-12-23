import SwiftUI

/// The window: what to do on the left, what there is to see on the right.
struct Desk: View {
    let engine: Engine
    @AppStorage("text") private var text = ""
    @AppStorage("size") private var size = 1.0
    @AppStorage("hand") private var hand = Hand.neat
    @State private var shown: Show.Tab
    @State private var question: Question?
    @State private var seed = 1
    private let held: Bool                                // on one tab, for a picture of the window

    init(engine: Engine, tab: Show.Tab? = nil) {
        self.engine = engine
        held = tab != nil
        _shown = State(initialValue: tab ?? .live)
    }

    enum Hand: String, CaseIterable {
        case neat, own
        var name: String { self == .neat ? "Аккуратный" : "Как в моих тетрадях" }
        /// What the engine is asked for. The writer's own hand is written as it is on paper: small, narrow, on every row.
        func layout(size: Double) -> [String: any Sendable] {
            self == .neat ? ["hand": "neat-hand", "size": size] : ["hand": "handwriting", "size": size * 0.7, "width": 0.8, "lines": 0.5]
        }
    }

    /// Things only a person at the machine can answer before it moves.
    enum Question: String, Identifiable {
        case home, still, calibrate, pencil, marks, lifts
        var id: String { rawValue }
        var title: String {
            switch self {
            case .home: "Справа от тетради свободно?"
            case .still: "Голову не двигали?"
            case .calibrate: "Стол пустой?"
            case .pencil: "Держатель пустой?"
            case .marks: "Место для пробы свободно?"
            case .lifts: "Справа от тетради свободно?"
            }
        }
        func detail(pencilIn: Bool, longPen: Bool) -> String {
            switch self {
            case .home: "Головка уйдёт вправо и опустится до самого стола. Последние 3 см справа должны быть пустыми, тетрадь не свисает и не толще 8 мм: толстую клади после. " + (longPen ? "Вынь ручку: она длиннее, чем можно. Потом вставь её заново." : pencilIn ? "Карандаш оставь так, как вставил." : "Вынь карандаш из держателя.")
            case .still: "Ручка остаётся в держателе. Плоттер найдёт дом только по столу и вбок, а высоту возьмёт прежнюю. Если голову поднимали или опускали рукой, жми «Нет»."
            case .calibrate: "Телефон снимет голый стол и запомнит масштаб. Убери тетрадь и ремни."
            case .pencil: "Головка встанет над страницей на высоте касания. Вставь карандаш до бумаги и зажми винтами."
            case .marks: "Карандаш поставит 9 чёрточек и 5 крестиков в середине нижней части страницы, 5 × 2 см."
            case .lifts: "Головка справа от тетради 60 раз быстро поднимется и опустится. Если моторы успевают, писать будет быстрее."
            }
        }
        var button: String { self == .calibrate ? "Да, снимай" : self == .still ? "Не двигали" : "Да, поехали" }
    }

    private var state: EngineState? { engine.state }
    /// "offline" is the window's own word: the engine has not answered yet.
    private var stage: String { state?.stage ?? "offline" }

    var body: some View {
        HStack(spacing: 0) {
            panel.frame(width: 330)
            Divider()
            Show(engine: engine, tab: $shown).frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .onChange(of: stage, initial: true) { _, new in
            guard !held else { return }
            switch new {
            case "planned", "starting": shown = .preview
            case "write", "disconnected", "look": shown = .live
            case "swap": shown = .machine
            case "finished": shown = .written
            default: break
            }
        }
        .onChange(of: state?.pictures["written"]) { old, new in if !held, old != nil || stage == "write", new != nil, state?.isWaiting != true { shown = .written } }
        .onChange(of: shown, initial: true) { _, new in engine.watchingLive = new == .live }
        .confirmationDialog(question?.title ?? "", isPresented: Binding(get: { question != nil }, set: { if !$0 { question = nil } }), presenting: question) { asked in
            Button(asked.button) { answer(asked) }
            Button("Нет", role: .cancel) {}
        } message: { Text($0.detail(pencilIn: state?.pencil != "none", longPen: state?.long_pen == true)) }
    }

    // MARK: The panel

    private var panel: some View {
        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 8) {
                Light(on: state?.plotter.connected == true, warn: state?.plotter.homed == false, name: "Плоттер",
                      note: state?.plotter.connected != true ? "не подключён" : state?.plotter.homed == true ? "готов" : "не знает, где дом")
                Light(on: state?.phone.connected == true, warn: state?.phone.trouble != nil || (state?.phone.battery ?? 100) < 15, name: "Телефон",
                      note: state?.phone.connected == true ? "видит стол" + (state?.phone.battery.map { ", заряд \($0) %" } ?? "") : state?.phone.trouble.map(Said.plainly) ?? "нет связи")
                Light(on: state?.page != nil || state?.report != nil || state?.pages != nil, warn: false, name: "Тетрадь", note: pageNote)
            }
            Divider()
            if let state, state.isRunning {
                Run(engine: engine, state: state)
            } else {
                if stage == "finished", let pages = state?.pages { Finished(pages: pages, took: engine.took) }
                if !engine.rest.isEmpty, engine.rest != text { leftOver }
                writing
            }
        }
        .padding(18)
        .frame(maxHeight: .infinity, alignment: .top)
    }

    private var leftOver: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Осталось не написано: \(Words.characters(engine.rest.count))").font(.callout)
            Button("Оставить в поле только остаток") { text = engine.rest }.controlSize(.small)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(.orange.opacity(0.13), in: .rect(cornerRadius: 10))
    }

    @ViewBuilder private var writing: some View {
        TextEditor(text: $text)
            .font(.body)
            .scrollContentBackground(.hidden)
            .padding(8)
            .background(.background.secondary, in: .rect(cornerRadius: 8))
            .overlay(alignment: .topLeading) {
                if text.isEmpty { Text("Вставь текст конспекта").foregroundStyle(.tertiary).padding(.horizontal, 13).padding(.vertical, 8).allowsHitTesting(false) }
            }
        Picker("Почерк", selection: $hand) { ForEach(Hand.allCases, id: \.self) { Text($0.name) } }
        HStack {
            Text("Размер")
            Slider(value: $size, in: 0.8...1.4, step: 0.05)
            Text(size, format: .percent.precision(.fractionLength(0))).monospacedDigit().frame(width: 46, alignment: .trailing)
        }
        if let message {
            Label { Text(message).textSelection(.enabled).fixedSize(horizontal: false, vertical: true) } icon: { Image(systemName: "exclamationmark.triangle.fill") }
                .font(.callout).foregroundStyle(.red)
        }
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

    @ViewBuilder private var main: some View {
        switch stage {
        case "offline": Working("Запускаю движок")
        case "disconnected": Big("Подключить плоттер") { engine.act("connect") }
        case "not_homed":
            if state?.long_pen == true {
                Big("Продолжить с этой ручкой") { question = .still }
                Button("Искать дом без ручки") { question = .home }.buttonStyle(Wide())
            } else { Big("Искать дом") { question = .home } }
        case "homed", "page", "finished":
            if state?.calibrated == false { Big("Снять пустой стол") { question = .calibrate } }
            else if state?.pencil != "learned", paper == nil { Big("Найти страницу") { engine.act("find") } }
            else if state?.pencil == "none" { Big("Вставить карандаш") { question = .pencil } }
            else if state?.pencil == "set" { Big("Пробные штрихи") { question = .marks } }
            else {
                // After a finished run the same text is still there: it is offered again, but not urged.
                Button("Разложить на странице") { plan() }.buttonStyle(Wide(colour: stage == "finished" ? nil : .accentColor)).disabled(text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        case "planned": planned
        default:
            Working(Self.doing[stage] ?? "Работаю")
            if stage != "connect", stage != "plan" { Stop(engine: engine) }
        }
    }

    /// A text longer than the page is written to its end, unless only this page is asked for.
    @ViewBuilder private var planned: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let report = state?.report { Text(summary(report)).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true) }
            if let rest = state?.report?.rest_characters, rest > 0 {
                Big("Написать всё") { engine.act("write", ["all": true]) }
                Button("Только эту страницу") { engine.act("write") }.buttonStyle(Wide())
            } else {
                Big("Писать") { engine.act("write") }
            }
            Button("Разложить иначе") { seed += 1; plan() }.buttonStyle(.link)
        }
    }

    private static let doing = ["connect": "Подключаю", "home": "Ищу дом", "resume": "Ищу дом", "calibrate": "Снимаю стол", "find": "Ищу страницу", "plan": "Раскладываю текст",
                                "set_pen": "Подвожу держатель", "park": "Отъезжаю", "test_pen": "Пробую карандаш", "test_lifts": "Проверяю подъём"]

    private var ready: Bool { !engine.busy && state?.plotter.homed == true }
    private var paper: Double? { state?.page?.height_mm }
    private var message: String? {
        if !engine.refusal.isEmpty { return Said.plainly(engine.refusal) }
        if let error = state?.error, !error.isEmpty { return Said.plainly(error) }
        return state?.job.state == "stopped" ? "Остановлено, карандаш поднят" : nil
    }
    private var pageNote: String {
        guard let page = state?.page else { return state?.report != nil || state?.pages != nil ? "найдена" : "ещё не искал" }
        let height = page.height_mm.map { "высота " + $0.formatted(.number.precision(.fractionLength(1))) + " мм" }
        let rows = page.free_rows.flatMap { $0.count == 2 ? "строки \($0[0])–\($0[1])" : nil }
        return [height, rows].compactMap { $0 }.joined(separator: ", ")
    }

    private func summary(_ report: EngineState.Report) -> String {
        var parts: [String] = []
        if let minutes = report.minutes { parts.append("Страница займёт около \(Int(minutes.rounded(.up))) мин") }
        if let rest = report.rest_characters, rest > 0 {
            let whole = text.trimmingCharacters(in: .whitespacesAndNewlines).count, here = whole - rest
            let pages = here > 0 ? 1 + Int((Double(rest) / Double(here)).rounded(.up)) : nil
            parts.append(pages.map { "Всего выйдет около \(Words.pages($0, of: true)), после каждой попрошу перевернуть" } ?? "На эту страницу всё не влезет")
        } else if let rows = report.rows, rows.count == 2 { parts.append("Строки \(rows[0])–\(rows[1])") }
        return parts.map { $0 + "." }.joined(separator: " ")
    }

    private func plan() { engine.act("plan", hand.layout(size: size).merging(["text": text, "seed": seed]) { $1 }) }

    private func answer(_ asked: Question) {
        switch asked {
        case .home: engine.act("home", ["clear": true, "pen_out": state?.long_pen == true])
        case .still: engine.act("resume", ["still": true])
        case .calibrate: engine.act("calibrate")
        case .pencil: engine.act("set_pen", ["paper": paper ?? 5])
        case .lifts: engine.act("test_lifts", ["speed": 10])
        case .marks: engine.act("test_pen", ["paper": paper ?? 5, "x": 75, "y": 170])
        }
    }
}

// MARK: - A run over the pages

/// Which page, how long still, what the camera sees, and the three things a person can say.
private struct Run: View {
    let engine: Engine, state: EngineState

    private var now: Int { state.isWaiting ? (state.pages?.written ?? 0) + 1 : state.pages?.now ?? 1 }
    private var total: Int { max(state.pages?.total ?? 1, now) }
    private var percent: Int { state.job.percent ?? 0 }

    var body: some View {
        VStack(alignment: .leading, spacing: 14) {
            VStack(alignment: .leading, spacing: 3) {
                Text(doing).font(.callout.weight(.medium)).foregroundStyle(.secondary)
                Text(total > 1 ? "Страница \(now) из \(total)" : "Страница \(now)").font(.title.weight(.semibold))
            }
            Strip(written: state.pages?.written ?? 0, now: now, total: total, share: state.stage == "write" ? Double(percent) / 100 : nil)
            if state.stage == "write" { ProgressView(value: Double(percent), total: 100) }
            Text(facts).font(.callout).foregroundStyle(.secondary).monospacedDigit()
            if state.isWaiting, let swap = state.swap { Seen(swap: swap) }
            if !engine.refusal.isEmpty { Text(Said.plainly(engine.refusal)).font(.callout).foregroundStyle(.red).fixedSize(horizontal: false, vertical: true) }
            Spacer(minLength: 0)
            VStack(spacing: 8) {
                if state.stage == "swap" { Big("Продолжить") { engine.act("continue") }.help("Страница перевёрнута: посмотри на неё сейчас") }
                if state.isWaiting {
                    Button("Хватит страниц") { engine.act("finish") }.buttonStyle(Wide()).help("Закончить на этом. Ненаписанный текст сохранится")
                }
                Stop(engine: engine)
            }
        }
    }

    private var doing: String {
        switch state.stage {
        case "write": "Пишу, \(percent) %"
        case "swap": "Жду следующую страницу"
        case "look": "Рассматриваю страницу"
        default: "Сейчас начну писать"
        }
    }

    private var facts: String {
        var parts: [String] = []
        if let minutes = state.pages?.minutes_left, minutes > 0 { parts.append("Писать ещё около \(Words.time(minutes * 60))") }
        if state.isWaiting, let rest = state.pages?.rest_characters, rest > 0 { parts.append("осталось \(Words.characters(rest))") }
        return parts.joined(separator: ", ")
    }
}

/// One small sheet for each page.
private struct Strip: View {
    let written: Int, now: Int, total: Int, share: Double?

    var body: some View {
        if total <= 1 { EmptyView() } else if total <= 9 {
            HStack(spacing: 7) { ForEach(1...total, id: \.self) { sheet($0) } }
                .accessibilityElement().accessibilityLabel("Написано страниц: \(written) из \(total)")
        } else {
            ProgressView(value: Double(written) + (share ?? 0), total: Double(total)) { Text("Написано страниц: \(written)").font(.callout) }
        }
    }

    private func sheet(_ number: Int) -> some View {
        let done = number <= written, current = number == now && !done
        return RoundedRectangle(cornerRadius: 3.5)
            .fill(done ? Color.accentColor : Color.primary.opacity(0.06))
            .overlay(alignment: .top) {
                if current, let share { Rectangle().fill(Color.accentColor.opacity(0.32)).frame(height: 33 * share) }
            }
            .clipShape(.rect(cornerRadius: 3.5))
            .overlay { RoundedRectangle(cornerRadius: 3.5).strokeBorder(done || current ? Color.accentColor : Color.primary.opacity(0.16), lineWidth: current ? 2 : 1) }
            .overlay {
                if done { Image(systemName: "checkmark").font(.system(size: 11, weight: .bold)).foregroundStyle(.white) }
                else { Text("\(number)").font(.system(size: 12, weight: current ? .semibold : .regular)).foregroundStyle(current ? Color.primary : Color.secondary) }
            }
            .frame(width: 26, height: 33)
    }
}

/// What the camera sees, in plain words, and how long the page has lain still.
private struct Seen: View {
    let swap: EngineState.Swap

    var body: some View {
        let words = Sight(swap)
        HStack(alignment: .top, spacing: 11) {
            Image(systemName: words.symbol).font(.system(size: 17, weight: .medium)).foregroundStyle(words.colour).frame(width: 24, height: 22)
            VStack(alignment: .leading, spacing: 3) {
                Text(words.title).fontWeight(.semibold)
                Text(words.detail).font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
                if swap.sees == "new", swap.hint?.isEmpty != false { Steady(swap: swap).padding(.top, 5) }
            }
            Spacer(minLength: 0)
        }
        .padding(12)
        .background(words.colour.opacity(0.11), in: .rect(cornerRadius: 10))
        .accessibilityElement(children: .combine)
    }
}

/// Photos in a row on which the page lay still.
struct Steady: View {
    let swap: EngineState.Swap
    var body: some View {
        let needed = max(swap.steady_needed ?? 3, 1), have = min(swap.steady ?? 0, needed)
        HStack(spacing: 5) {
            ForEach(0..<needed, id: \.self) { Capsule().fill($0 < have ? Color.green : Color.primary.opacity(0.15)).frame(width: 22, height: 5) }
            Text("\(have) из \(needed)").font(.caption).monospacedDigit().foregroundStyle(.secondary).padding(.leading, 3)
        }
    }
}

/// The engine's word for what lies on the plate, for a person.
struct Sight {
    let title: String, detail: String, symbol: String, colour: Color

    init(_ swap: EngineState.Swap) {
        let told = swap.hint?.isEmpty == false, steady = (swap.steady ?? 0) >= (swap.steady_needed ?? 3)
        let known: (String, String, String, Color) = switch swap.sees {
        case "new" where told: ("Страница не подошла", "", "exclamationmark.triangle.fill", .orange)
        case "new" where steady: ("Новая страница", "Лежит ровно и неподвижно.", "checkmark.circle.fill", .green)
        case "unsure" where told: ("Нет снимка с телефона", "", "iphone.slash", .orange)
        case "same": ("Та же страница", "Сними ремни и переверни её. Я подожду.", "doc.text", .blue)
        case "hand": ("Рука над столом", "Меняй спокойно. Продолжу, когда уберёшь руки.", "hand.raised.fill", .orange)
        case "empty": ("Стол пустой", "Положи тетрадь и закрепи её ремнями.", "rectangle.dashed", .orange)
        case "new": ("Новая страница", "Проверяю, что она лежит неподвижно.", "checkmark.circle.fill", .green)
        case "full": ("Страница исписана", "Нужна страница со свободными строками.", "doc.text.fill", .orange)
        case "crooked": ("Лежит криво", "Поправь тетрадь: край вдоль края стола.", "rotate.right", .orange)
        case "dark": ("Слишком темно", "Включи свет, страницу не видно.", "lightbulb.slash.fill", .orange)
        default: ("Не разберу, что на столе", "Поправь тетрадь или включи свет.", "questionmark.circle.fill", .orange)
        }
        let hint = swap.hint ?? "", plain = Said.plainly(hint)
        detail = if hint.isEmpty { known.1 } else if swap.sees == "unsure", plain.first?.isLowercase == true { "Телефон " + plain } else { plain }
        (title, symbol, colour) = (known.0, known.2, known.3)
    }
}

private struct Finished: View {
    let pages: EngineState.Pages, took: TimeInterval?
    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: "checkmark.circle.fill").font(.system(size: 28)).foregroundStyle(.green)
            VStack(alignment: .leading, spacing: 2) {
                Text("Готово").font(.title2.weight(.semibold))
                Text("\(Words.pages(pages.written ?? 1))\(took.map { " за " + Words.time($0) } ?? "")").foregroundStyle(.secondary)
            }
        }
        .accessibilityElement(children: .combine)
    }
}

/// Russian endings and rounded times.
enum Words {
    static func pages(_ n: Int, of: Bool = false) -> String { "\(n) " + (of ? form(n, "страницы", "страниц", "страниц") : form(n, "страница", "страницы", "страниц")) }
    static func characters(_ n: Int) -> String { n.formatted(.number.locale(Locale(identifier: "ru"))) + " " + form(n, "знак", "знака", "знаков") }
    static func time(_ seconds: Double) -> String {
        let minutes = max(1, Int((seconds / 60).rounded()))
        return minutes < 60 ? "\(minutes) мин" : "\(minutes / 60) ч" + (minutes % 60 > 0 ? " \(minutes % 60) мин" : "")
    }
    private static func form(_ n: Int, _ one: String, _ few: String, _ many: String) -> String {
        let tens = n % 100, last = n % 10
        return tens / 10 == 1 || last == 0 || last > 4 ? many : last == 1 ? one : few
    }
}

// MARK: - Pieces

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
    var body: some View { Button(title, action: action).buttonStyle(Wide(colour: .accentColor)) }
}

/// Always in the same place, and on the Escape key.
private struct Stop: View {
    let engine: Engine
    var body: some View {
        Button { engine.act("stop") } label: {
            HStack(spacing: 8) { Image(systemName: "stop.fill"); Text("Стоп"); Text("esc").font(.caption.weight(.medium)).opacity(0.75) }
        }
        .buttonStyle(Wide(colour: .red)).keyboardShortcut(.escape, modifiers: [])
    }
}

/// The one thing to do next. It keeps its colour when another window is in front: Stop has to be found at a glance.
/// Without a colour it is the second choice.
private struct Wide: ButtonStyle {
    var colour: Color?
    @Environment(\.isEnabled) private var enabled
    func makeBody(configuration: Configuration) -> some View {
        configuration.label
            .font(.headline).foregroundStyle(!enabled ? Color.gray : colour == nil ? Color.primary : Color.white)
            .frame(maxWidth: .infinity, minHeight: 40)
            .background(!enabled ? Color.gray.opacity(0.22) : colour ?? Color.primary.opacity(0.09), in: .rect(cornerRadius: 10))
            .opacity(configuration.isPressed ? 0.75 : 1)
            .contentShape(.rect)
    }
}

private struct Working: View {
    let title: String
    init(_ title: String) { self.title = title }
    var body: some View { HStack(spacing: 10) { ProgressView().controlSize(.small); Text(title) }.frame(height: 32) }
}
