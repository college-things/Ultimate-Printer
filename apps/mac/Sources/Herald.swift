import Foundation

/// Decides when something is worth saying aloud. It hears every state of the engine and the time, and knows nothing of sound.
struct Herald {
    enum News: Equatable, Sendable {
        case swap(page: Int, of: Int?)                    // page finished, change it
        case waiting                                      // the same, softly, again
        case hand, same, empty, crooked, dark, full, unsure
        case refused(String)                              // new and flat, but the text cannot go on it
        case blind                                        // no photos: the phone was bumped or unplugged
        case starting
        case finished(pages: Int)
        case trouble(String)
    }

    static let remindEvery = 30.0, remindTimes = 5
    static let complainEvery = 20.0, complainTimes = 5

    private var stage: String?
    private var page = 0                                  // the page this waiting began after
    private var reminded = 0, complained = 0
    private var spoke = 0.0, complainedAt = -Double.infinity
    private var sees = "", since = 0.0
    private var touched = false                           // the person has begun to change the page
    private var error = ""

    mutating func hear(_ state: EngineState, at now: Double) -> News? {
        let before = stage
        stage = state.stage
        defer { error = state.error }
        let ran = before == "write" || before.map(EngineState.waiting.contains) == true

        if !state.error.isEmpty, state.error != error, before != nil, ran { return .trouble(state.error) }
        switch state.stage {
        case "swap", "look":
            let done = state.pages?.written ?? 1
            if before.map(EngineState.waiting.contains) != true || done != page {
                (page, reminded, complained, spoke, complainedAt) = (done, 0, 0, now, -.infinity)
                (sees, since, touched) = ("", now, false)
                return .swap(page: done, of: state.pages?.total)
            }
            return wait(state.swap?.sees ?? "", hint: state.swap?.hint ?? "", looking: state.stage == "look", at: now)
        case "starting" where before != "starting":
            spoke = now
            return .starting
        case "finished" where before != nil && before != "finished":
            return .finished(pages: state.pages?.written ?? 1)
        default:
            return nil
        }
    }

    private mutating func wait(_ word: String, hint: String, looking: Bool, at now: Double) -> News? {
        if word != sees { (sees, since) = (word, now) }
        if ["hand", "empty", "new"].contains(word) { touched = true }
        let held = now - since
        // While the page is being turned a hand belongs there, and the old page is still there before that.
        let complaint: News? = switch word {
        case "hand" where held >= (looking ? 1.5 : 12): .hand
        case "same" where touched && held >= 3 || looking && held >= 1.5: .same
        case "empty" where held >= 15: .empty
        case "crooked" where held >= 3: .crooked
        case "dark" where held >= 3: .dark
        case "full" where held >= 2: .full
        case "unsure" where held >= 4 && !hint.isEmpty: .blind
        case "unsure" where held >= 10: .unsure
        case "new" where !hint.isEmpty: .refused(hint)
        default: nil
        }
        if let complaint, complained < Self.complainTimes, now - complainedAt >= Self.complainEvery, now - spoke >= 4 {
            complained += 1
            (spoke, complainedAt) = (now, now)
            return complaint
        }
        if word != "new", reminded < Self.remindTimes, now - spoke >= Self.remindEvery {
            reminded += 1
            spoke = now
            return .waiting
        }
        return nil
    }
}

/// The languages the voice can speak. The window itself is Russian.
enum Tongue: String, CaseIterable, Identifiable, Sendable {
    case ru, uk, en
    var id: String { rawValue }
    var name: String { switch self { case .ru: "Русский"; case .uk: "Українська"; case .en: "English" } }

    func say(_ news: Herald.News) -> String {
        switch news {
        case let .swap(page, total):
            let known = total.map { $0 > page ? $0 : 0 } ?? 0
            return switch self {
            case .ru: "Страница \(page)\(known > 0 ? " из \(known)" : "") готова. Сними ремни, переверни страницу и закрепи её снова."
            case .uk: "Сторінка \(page)\(known > 0 ? " з \(known)" : "") готова. Зніми ремінці, перегорни сторінку і закріпи її знову."
            case .en: "Page \(page)\(known > 0 ? " of \(known)" : "") is done. Take the straps off, turn the page and fasten it again."
            }
        case .waiting: return pick("Жду следующую страницу.", "Чекаю на наступну сторінку.", "I am waiting for the next page.")
        case .hand: return pick("Вижу руку. Убери её со стола, и я продолжу.", "Бачу руку. Прибери її зі столу, і я продовжу.", "I see a hand. Take it away and I will go on.")
        case .same: return pick("Это та же страница. Переверни её.", "Це та сама сторінка. Перегорни її.", "This is the same page. Please turn it.")
        case .empty: return pick("Стол пустой. Положи тетрадь и закрепи её ремнями.", "Стіл порожній. Поклади зошит і закріпи його ремінцями.", "The plate is empty. Lay the notebook down and fasten it.")
        case .crooked: return pick("Тетрадь лежит криво. Поправь её.", "Зошит лежить криво. Поправ його.", "The notebook lies crooked. Please straighten it.")
        case .dark: return pick("Слишком темно, я не вижу страницу. Включи свет.", "Надто темно, я не бачу сторінку. Увімкни світло.", "It is too dark to see the page. Please turn on a light.")
        case .full: return pick("На этой странице нет места. Переверни ещё одну.", "На цій сторінці немає місця. Перегорни ще одну.", "There is no room on this page. Please turn another one.")
        case .unsure: return pick("Не могу разобрать страницу. Поправь тетрадь.", "Не можу розібрати сторінку. Поправ зошит.", "I cannot make out the page. Please straighten the notebook.")
        case let .refused(reason):
            let plain = Said.plainly(reason)
            return pick("Эта страница не подходит. " + (plain == reason ? "Положи другую." : plain), "Ця сторінка не підходить. Поклади іншу.", "This page will not do. Please try another one.")
        case .blind: return pick("Телефон не присылает снимки. Проверь кабель.", "Телефон не надсилає знімки. Перевір кабель.", "The phone sends no photos. Please check its cable.")
        case .starting: return pick("Страницу вижу. Начинаю писать.", "Сторінку бачу. Починаю писати.", "I see the page. I am starting to write.")
        case let .finished(pages): return pick("Готово. Написано страниц: \(pages).", "Готово. Написано сторінок: \(pages).", "All done. Pages written: \(pages).")
        case let .trouble(error):
            // Troubles are explained in the window's language only.
            let plain = Said.plainly(error)
            return pick("Нужна помощь. " + (plain == error ? "Посмотри в окно." : plain), "Потрібна допомога. Подивись у вікно.", "I need help. Please look at the window.")
        }
    }

    private func pick(_ ru: String, _ uk: String, _ en: String) -> String { switch self { case .ru: ru; case .uk: uk; case .en: en } }
}
