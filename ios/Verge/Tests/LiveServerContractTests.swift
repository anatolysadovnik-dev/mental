import Foundation
import Testing

@testable import Verge

/// Контракт «настоящий клиент ↔ настоящий сервер» для релиза десяти программ (#35).
///
/// Ходит настоящим `RidgeAPI` на локальный бэкенд и декодирует ответы моделями приложения.
/// Без конфигурации тесты пропускаются, в обычный прогон (CI, Xcode) не вмешиваются.
/// Запуск и подготовка пользователей: docs/RELEASE-v2.md, раздел «Проверка клиентом».
///
///     TEST_RUNNER_VERGE_LIVE_CONFIG=/tmp/verge-live.json xcodebuild test …
private struct LiveConfig: Decodable {
    struct Account: Decodable { let uid: Int; let token: String }
    let base: String
    let catalog: [String]
    let walk: [String]
    let accounts: [String: Account]

    static let current: LiveConfig? = {
        guard let path = ProcessInfo.processInfo.environment["VERGE_LIVE_CONFIG"],
              let data = FileManager.default.contents(atPath: path) else { return nil }
        return try? JSONDecoder().decode(LiveConfig.self, from: data)
    }()
}

private let live = LiveConfig.current

private func signIn(_ label: String) throws {
    let cfg = try #require(live)
    let acc = try #require(cfg.accounts[label])
    UserDefaults.standard.set(cfg.base, forKey: "ridge_base_url_override")
    RidgeAPI.shared.token = acc.token
    RidgeAPI.shared.userId = acc.uid
}

@Suite("Живой сервер: десять программ", .serialized, .enabled(if: live != nil))
struct LiveServerContractTests {

    @Test("Каталог: ровно ожидаемые коды, без внутренних версий и QA")
    func catalog() async throws {
        try signIn("catalog")
        let cfg = try #require(live)
        let modules = try await RidgeAPI.shared.modules()
        #expect(modules.map(\.code) == cfg.catalog)
        #expect(!modules.contains { $0.code.hasSuffix("_V2") || $0.code.hasPrefix("QA") })
        for m in modules { #expect(!m.name.isEmpty) }
    }

    @Test("Старт каждой программы из каталога: паспорт, запись, первый экран")
    func startEachCatalogProgram() async throws {
        let cfg = try #require(live)
        for code in cfg.catalog {
            try signIn("start-\(code)")
            let e = try await RidgeAPI.shared.enroll(moduleCode: code)
            #expect(e.module == code, "канонический код в ответе /enroll: \(code)")
            let status = try await RidgeAPI.shared.enrollmentStatus(eid: e.enrollmentId)
            #expect(status.module == code)
            let first = try await RidgeAPI.shared.daySteps(eid: e.enrollmentId)
            if first.isProgramTestDue {
                #expect(first.testKind == .entry, "\(code): v2 начинается с входного теста")
                let t = try await RidgeAPI.shared.programTest(eid: e.enrollmentId)
                #expect(!t.questions.isEmpty && !t.scale.isEmpty, "\(code): тест с вопросами и шкалой")
            } else {
                #expect(first.isActive, "\(code): v1 открывается на первом дне")
            }
        }
    }

    @Test("Маршрут v2 целиком: 42 дня, тесты, вопросы недели, финал")
    func walkEveryV2Program() async throws {
        let cfg = try #require(live)
        var rowsWithSecondPart: [String] = []
        for row in cfg.walk {
            try signIn("walk-\(row)")
            // запись в режиме test создаёт подготовительный скрипт (без суточного гейта дней);
            // клиент берёт её из списка, как «Мой путь»
            let list = try await RidgeAPI.shared.enrollments()
            let e = try #require(list.first, "\(row): нет подготовленной записи")
            let eid = e.id
            var days = 0, entry = 0, final = 0, weekQuestions = 0, pendingAudio = 0, partTwo = 0
            loop: for _ in 0..<400 {
                let d = try await RidgeAPI.shared.daySteps(eid: eid)
                switch d.status {
                case "completed":
                    break loop
                case "program_test_due":
                    let t = try await RidgeAPI.shared.programTest(eid: eid)
                    if d.testKind == .entry { entry += 1 } else { final += 1 }
                    let answers = Dictionary(uniqueKeysWithValues: t.questions.map { ($0.id, 1) })
                    _ = try await RidgeAPI.shared.submitProgramTest(eid: eid, answers: answers)
                case "selfcheck_due":
                    let q = try await RidgeAPI.shared.selfcheckQuestions(eid: eid)
                    #expect(q.questions.count == 5, "\(row): пять вопросов недели")
                    weekQuestions += 1
                    _ = try await RidgeAPI.shared.submitSelfcheck(
                        eid: eid, answers: Dictionary(uniqueKeysWithValues: q.questions.map { ($0.q, 1) }),
                        morning: [:], evening: [:])
                default:
                    #expect(d.isActive, "\(row): неожиданный статус \(d.status)")
                    #expect(d.steps.contains { $0.kind == .focustask })
                    for s in d.steps where s.kind == .audio {
                        // шаг без записи приходит без кода — клиент обязан его пережить
                        if s.available == false { #expect(s.code == nil); pendingAudio += 1 }
                    }
                    partTwo += d.steps.filter { $0.kind == .text && ($0.part == 2 || $0.continues) }.count
                    _ = try await RidgeAPI.shared.closeDay(
                        eid: eid, taskStatus: d.day == 7 ? nil : .done, taskAnswer: nil,
                        quizAnswer: nil, reflection: ["ответ", "ответ"])
                    days += 1
                }
            }
            #expect(days == 42, "\(row): дней \(days)")
            #expect(entry == 1 && final == 1 && weekQuestions == 5, "\(row): тесты \(entry)/\(final), вопросы недели \(weekQuestions)")
            #expect(pendingAudio == 6, "\(row): аудио без записи — \(pendingAudio)")
            // у PROCR практики однодневные — второй части там нет по замыслу
            if partTwo > 0 { rowsWithSecondPart.append(row) }
            let status = try await RidgeAPI.shared.enrollmentStatus(eid: eid)
            #expect(status.module == e.module)
            #expect(status.status == .completed)
        }
        #expect(rowsWithSecondPart.count == cfg.walk.count - 1, "вторая часть практики: \(rowsWithSecondPart)")
        #expect(!rowsWithSecondPart.contains("PROCR"))
    }
}
