import SwiftUI

/// The right side: the camera's picture, the machine drawn, the plan, and what has been written.
struct Show: View {
    enum Tab: String, CaseIterable { case live = "Сейчас", machine = "Машина", preview = "План", written = "Написано" }

    let engine: Engine
    @Binding var tab: Tab
    @AppStorage("sound") private var sound = true
    @State private var picked: Int?
    @State private var leave: Notices.Leave?

    private var state: EngineState? { engine.state }
    private var stage: String { state?.stage ?? "" }

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 12) {
                Picker("", selection: $tab) { ForEach(Tab.allCases, id: \.self) { Text($0.rawValue).tag($0) } }
                    .pickerStyle(.segmented).labelsHidden().fixedSize()
                Spacer()
                if state?.isRunning == true, leave == .notAsked {
                    Button("Уведомлять") { Task { leave = await Notices.ask() } }.help("Прислать уведомление, когда окна не видно, а страницу пора менять")
                }
                Button { sound.toggle() } label: { Image(systemName: sound ? "speaker.wave.2.fill" : "speaker.slash.fill").frame(width: 22) }
                    .help(sound ? "Выключить звук и голос" : "Включить звук и голос").accessibilityLabel(sound ? "Выключить звук" : "Включить звук")
                SettingsLink { Image(systemName: "gearshape") }.help("Язык голоса и уведомления").accessibilityLabel("Настройки")
            }
            .buttonStyle(.borderless)
            .padding(.horizontal, 16).frame(height: 48)
            content.frame(maxWidth: .infinity, maxHeight: .infinity).padding([.horizontal, .bottom], 16)
        }
        .background(.background.secondary)
        .task { if !Studio.asked { leave = await Notices.leave() } }
    }

    @ViewBuilder private var content: some View {
        switch tab {
        case .live: live
        case .machine: machine
        case .preview: preview
        case .written: written
        }
    }

    // MARK: Now

    /// While a page is waited for this is the engine's newest photo, not the stream: both at once are too much for the phone.
    @ViewBuilder private var live: some View {
        if state?.isWaiting == true {
            Photo(image: engine.pictures["swap"], nothing: "Жду первый снимок").overlay(alignment: .bottom) {
                if let swap = state?.swap { Badge(swap: swap, looking: stage == "look").padding(14) }
            }
        } else {
            Photo(image: engine.pictures["live"], turned: true, nothing: "Нет картинки с телефона")       // the phone hangs upside down
        }
    }

    // MARK: The machine drawn

    @ViewBuilder private var machine: some View {
        if stage == "swap" {
            TurnThePage(done: state?.pages?.written ?? 1, total: state?.pages?.total, photo: engine.pictures["swap"], sees: state?.swap)
        } else {
            let mode: MachineScene.Mode = stage == "write" ? .writing(Double(state?.job.percent ?? 0) / 100) : .still(stage == "finished" ? Pose(check: 1) : Pose(written: 0))
            MachineScene(mode: mode).stage()
        }
    }

    // MARK: Plan and result

    private var preview: some View {
        Photo(image: engine.pictures["preview"], nothing: "Плана ещё нет").overlay(alignment: .top) {
            if stage == "starting" { Countdown(left: state?.swap?.ready_in, page: (state?.pages?.written ?? 0) + 1).padding(18) }
        }
    }

    @ViewBuilder private var written: some View {
        let numbers = engine.sheets.keys.sorted()
        VStack(spacing: 12) {
            Photo(image: picked.flatMap { engine.sheets[$0] } ?? numbers.last.flatMap { engine.sheets[$0] } ?? engine.pictures["written"], nothing: "Ещё ничего не написано")
            if numbers.count > 1 {
                HStack(spacing: 10) {
                    ForEach(numbers, id: \.self) { number in
                        let chosen = number == picked ?? numbers.last
                        Button { picked = number } label: {
                            VStack(spacing: 4) {
                                Image(nsImage: engine.sheets[number]!).resizable().scaledToFill().frame(width: 54, height: 66).clipShape(.rect(cornerRadius: 5))
                                    .overlay { RoundedRectangle(cornerRadius: 5).strokeBorder(chosen ? Color.accentColor : .primary.opacity(0.15), lineWidth: chosen ? 2.5 : 1) }
                                Text("\(number)").font(.caption).monospacedDigit().foregroundStyle(chosen ? Color.primary : Color.secondary)
                            }
                        }
                        .buttonStyle(.plain).accessibilityLabel("Страница \(number)")
                    }
                }
            }
        }
        .onChange(of: stage) { _, new in if new == "write" { picked = nil } }
    }
}

private struct Photo: View {
    let image: NSImage?
    var turned = false
    let nothing: String

    var body: some View {
        Group {
            if let image {
                Image(nsImage: image).resizable().interpolation(.high).scaledToFit().rotationEffect(turned ? .degrees(180) : .zero).clipShape(.rect(cornerRadius: 10))
            } else {
                ContentUnavailableView(nothing, systemImage: "photo")
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
}

/// What was seen, on the photo itself.
private struct Badge: View {
    let swap: EngineState.Swap, looking: Bool
    var body: some View {
        let words = Sight(swap)
        HStack(spacing: 9) {
            if looking { ProgressView().controlSize(.small) } else { Image(systemName: words.symbol).foregroundStyle(words.colour) }
            Text(looking ? "Раскладываю текст на странице" : words.title).fontWeight(.semibold)
            if swap.sees == "new", swap.hint?.isEmpty != false, !looking { Steady(swap: swap) }
        }
        .padding(.horizontal, 15).padding(.vertical, 10)
        .background(.regularMaterial, in: .capsule)
        .shadow(color: .black.opacity(0.18), radius: 8, y: 2)
    }
}

private struct Countdown: View {
    let left: Double?, page: Int
    var body: some View {
        let seconds = max(left ?? 5, 0)
        HStack(spacing: 18) {
            ZStack {
                Circle().stroke(.primary.opacity(0.12), lineWidth: 7)
                Circle().trim(from: 0, to: min(seconds / 5, 1)).stroke(Color.accentColor, style: StrokeStyle(lineWidth: 7, lineCap: .round)).rotationEffect(.degrees(-90))
                    .animation(.linear(duration: 0.5), value: seconds)
                Text("\(Int(seconds.rounded(.up)))").font(.system(size: 40, weight: .semibold, design: .rounded)).monospacedDigit().contentTransition(.numericText())
            }
            .frame(width: 84, height: 84)
            VStack(alignment: .leading, spacing: 4) {
                Text("Начинаю страницу \(page)").font(.title2.weight(.semibold))
                Text("Руки со стола. Esc остановит.").foregroundStyle(.secondary)
            }
        }
        .padding(.horizontal, 24).padding(.vertical, 18)
        .background(.regularMaterial, in: .rect(cornerRadius: 22))
        .shadow(color: .black.opacity(0.22), radius: 18, y: 6)
        .accessibilityElement(children: .combine)
    }
}

// MARK: - Turn the page

/// How to change the page: the machine drawn, the four things to do, and the camera's own view in the corner.
private struct TurnThePage: View {
    let done: Int, total: Int?, photo: NSImage?, sees: EngineState.Swap?
    @State private var step = 0
    @Environment(\.accessibilityReduceMotion) private var system
    @Environment(\.studio) private var studio

    private static let steps = ["Сними ремни", "Переверни страницу", "Закрепи ремни", "Убери руки"]

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text("Переверни страницу").font(.title.weight(.semibold))
                Text("Страница \(done) готова. Дальше страница \(done + 1)\(total.map { $0 > done ? " из \($0)" : "" } ?? "").").foregroundStyle(.secondary)
            }
            if system || studio?.still == true { stills } else {
                MachineScene(mode: .swap) { step = $0 }.stage().overlay(alignment: .bottomTrailing) { corner }
                HStack(spacing: 8) { ForEach(0..<4, id: \.self) { label($0, now: $0 == (studio.map { Pose.step(at: $0.time) } ?? step)) } }
            }
        }
    }

    private func label(_ index: Int, now: Bool) -> some View {
        HStack(spacing: 8) {
            Text("\(index + 1)").font(.callout.weight(.bold)).monospacedDigit().foregroundStyle(now ? Color.white : Color.secondary)
                .frame(width: 24, height: 24).background(now ? Color.accentColor : Color.primary.opacity(0.09), in: .circle)
            Text(Self.steps[index]).font(.callout.weight(now ? .semibold : .regular)).foregroundStyle(now ? Color.primary : Color.secondary)
                .lineLimit(2).fixedSize(horizontal: false, vertical: true)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 9).frame(maxWidth: .infinity, minHeight: 46)
        .background(now ? Color.accentColor.opacity(0.12) : Color.primary.opacity(0.035), in: .rect(cornerRadius: 10))
        .animation(.easeOut(duration: 0.25), value: now)
    }

    private var stills: some View {
        Grid(horizontalSpacing: 12, verticalSpacing: 12) {
            ForEach([0, 2], id: \.self) { first in
                GridRow {
                    ForEach([first, first + 1], id: \.self) { index in
                        VStack(spacing: 6) {
                            MachineScene(mode: .still(Pose.stills[index])).stage()
                            label(index, now: false)
                        }
                    }
                }
            }
        }
    }

    @ViewBuilder private var corner: some View {
        if let photo {
            Image(nsImage: photo).resizable().scaledToFill().frame(width: 96, height: 124).clipShape(.rect(cornerRadius: 8))
                .overlay(alignment: .bottom) {
                    if let sees {
                        Image(systemName: Sight(sees).symbol).font(.system(size: 12, weight: .semibold)).foregroundStyle(Sight(sees).colour)
                            .frame(width: 26, height: 26).background(.regularMaterial, in: .circle).padding(6)
                    }
                }
                .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(.white.opacity(0.55), lineWidth: 1) }
                .shadow(color: .black.opacity(0.25), radius: 7, y: 2)
                .padding(12)
                .accessibilityLabel("Снимок стола")
        }
    }
}

private extension View {
    /// The ground the drawn machine stands on.
    func stage() -> some View {
        background(LinearGradient(colors: Backdrop.colours, startPoint: .top, endPoint: .bottom))
            .clipShape(.rect(cornerRadius: 12))
            .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(.primary.opacity(0.08)) }
    }
}

private enum Backdrop {
    static let colours = [colour(0.965, 0.205), colour(0.885, 0.135)]
    private static func colour(_ light: Double, _ dark: Double) -> Color {
        Color(nsColor: NSColor(name: nil) { $0.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? NSColor(white: dark, alpha: 1) : NSColor(white: light, alpha: 1) })
    }
}
