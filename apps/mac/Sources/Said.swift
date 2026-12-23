import Foundation

/// The engine speaks English, to scripts as well. What a person can put right is said here in the window's language;
/// anything else is shown as it came.
enum Said {
    private static let known: [(String, String)] = [
        ("the phone is not plugged in", "не подключён кабелем или выключена отладка по USB"),
        ("tap Allow USB debugging", "разреши на нём отладку по USB"),
        ("the phone is locked", "заблокирован, разблокируй его"),
        ("adb does not answer", "не отвечает, переткни кабель"),
        ("several Android devices", "подключено несколько телефонов, оставь один"),
        ("the app is not running", "приложение камеры не открыто"),
        ("the photo broke off", "Снимок оборвался. Проверь кабель телефона."),
        ("the live picture", "Видео с телефона прервалось."),
        ("homing failed", "Дом не найден. Посмотри, что на экране плоттера."),
        ("not homed", "Плоттер не знает, где он. Нажми «Искать дом»."),
        ("the plotter daemon is not running", "Плоттер не подключён."),
        ("expected one plotter port, found none", "Плоттер не найден. Включи его и подключи кабелем."),
        ("expected one plotter port", "Найдено несколько плоттеров. Оставь подключённым один."),
        ("the plotter did not answer", "Плоттер не ответил. Выключи и включи его."),
        ("no answer to", "Плоттер перестал отвечать. Выключи и включи его."),
        ("this needs firmware 2.0.3", "На плате старая прошивка, нужна 2.0.3."),
        ("flash firmware/", "На плате старая прошивка, нужна 1.6.1."),
        ("take it out before homing", "Ручка слишком длинная, чтобы искать дом с ней. Вынь её."),
        ("the pen cannot reach", "Карандаш туда не достаёт."),
        ("the pencil did not reach the paper", "Карандаш не достал до бумаги. Вставь его ещё раз, чуть ниже."),
        ("the test crosses cannot be made out", "Не вижу пробных крестиков на фото. Включи свет и попробуй ещё раз."),
        ("the test was not finished", "Проба прервана."),
        ("the lift lost", "Быстрый подъём не удался: моторы не успевают. Скорость осталась прежней."),
        ("the bed plate was not found", "Не вижу пустой стол. Убери всё со стола и включи свет."),
        ("what was found is not the square plate", "Не вижу стол целиком. Убери всё со стола и включи свет."),
        ("the notebook has moved", "Тетрадь сдвинулась. Разложи текст заново."),
        ("Inkwell's plotter tool is not built", "Не собрана часть Inkwell для плоттера."),
        ("no free rows", "На странице нет свободных строк. Переверни её."),
        ("no page is being waited for", "Сейчас страницу менять не нужно."),
        ("stopped by button", "Остановлено кнопкой на плате."),
        ("No page", "Не вижу страницу в клетку 5 мм. Включи свет и проверь, что она лежит на столе."),
        ("there is no text", "Нет текста."),
        ("busy:", "Подожди, ещё работаю."),
        ("lay the text out first", "Сначала разложи текст на странице."),
    ]

    static func plainly(_ message: String) -> String {
        known.first { message.localizedCaseInsensitiveContains($0.0) }?.1 ?? message
    }
}
