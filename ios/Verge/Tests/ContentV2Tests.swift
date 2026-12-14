import Foundation
import Testing

@testable import Verge

/// Программы схемы v2 (стандарт VERGE 2.0, задачи #36/#37): шаги задания, части текстовой
/// практики, авторские блоки, тест программы, вопросы недели без зон.

private func decode<T: Decodable>(_ json: String, as type: T.Type = T.self) throws -> T {
    try JSONDecoder().decode(T.self, from: Data(json.utf8))
}

@Suite("v2: декодирование")
struct ContentV2DecodingTests {

    @Test("Утро v2: блок недели, два шага задания, вторая часть практики")
    func morningV2() throws {
        let day: DayResponse = try decode(MockAPI.morningDayV2JSON)
        #expect(day.schema == 2)
        #expect(day.isActive)

        let block = try #require(day.steps.first)
        #expect(block.isBlock)
        #expect(block.blockKind == "week_start")
        #expect(block.body == "Знакомимся с тревогой.")

        let focus = try #require(day.steps.first { $0.kind == .focustask })
        #expect(focus.task?.steps.count == 2)
        #expect(focus.task?.steps.first?.title == "Вспомните два случая тревоги")
        #expect(focus.task?.steps.last?.title == nil)

        let text = try #require(day.steps.first { $0.kind == .text })
        #expect(text.part == 2)
        #expect(text.partsTotal == 2)
        #expect(text.previousPart == 1)
        #expect(text.continues == false)
    }

    @Test("Программа v1 без новых полей декодируется как раньше")
    func v1Defaults() throws {
        let day: DayResponse = try decode(MockAPI.morningDayJSON)
        #expect(day.schema == 1)
        let focus = try #require(day.steps.first { $0.kind == .focustask })
        #expect(focus.task?.steps.isEmpty == true)
        #expect(day.steps.allSatisfy { !$0.isBlock })
    }

    @Test("program_test_due: какой тест ждёт ответа")
    func programTestDue() throws {
        let entry: DayResponse = try decode(#"{"status":"program_test_due","kind":"entry","week":1,"steps":[]}"#)
        #expect(entry.isProgramTestDue)
        #expect(entry.testKind == .entry)
        let final: DayResponse = try decode(#"{"status":"program_test_due","kind":"final","week":6,"steps":[]}"#)
        #expect(final.testKind == .final)
        #expect(!final.isActive && !final.isSelfcheckDue)
    }

    @Test("Неделя ждёт вопросов: schema отличает v2 от самопроверки v1")
    func selfcheckDueSchema() throws {
        let v2: DayResponse = try decode(#"{"status":"selfcheck_due","week":1,"schema":2,"steps":[]}"#)
        #expect(v2.isSelfcheckDue && v2.schema == 2)
        let v1: DayResponse = try decode(#"{"status":"selfcheck_due","week":1,"steps":[]}"#)
        #expect(v1.schema == 1)
    }

    @Test("Тест программы: шкала, вопросы, блоки")
    func programTest() throws {
        let test: ProgramTest = try decode(MockAPI.programTestJSON)
        #expect(test.kind == .entry)
        #expect(test.scale.count == 5)
        #expect(test.questions.map(\.id) == ["T1", "T2"])
        #expect(test.blocks.first?.title == "Важное о безопасности")
    }

    @Test("Вопросы недели v2: без зоны в результате и в «Пути»")
    func noZones() throws {
        let result: SelfcheckResult = try decode(#"{"zone":null,"user_text":"","recommendation":"","critical_texts":[],"saved":true}"#)
        #expect(result.zone == nil)
        let status: EnrollmentStatusResponse = try decode(#"{"module":"ANX","name":"Тревога","status":"active","week":2,"day":1,"weeks":[{"week":1,"zone":null}],"schema":2}"#)
        #expect(status.weeks.count == 1)
        #expect(status.weeks.first?.zone == nil)
        let questions: SelfcheckQuestions = try decode(#"{"week":1,"schema":2,"title":"Пять вопросов недели","questions":[{"q":1,"question":"Я могу описать тревогу","options":["Совсем нет","Да, уверенно"]}],"morning_markers":[],"evening_markers":[]}"#)
        #expect(questions.schema == 2)
        #expect(questions.title == "Пять вопросов недели")
    }

    @Test("Части текстовой практики")
    func textParts() throws {
        let text: TextResolve = try decode(#"{"code":"T","title":"x","body":"A\n\nB","parts":["A","B"]}"#)
        #expect(text.part(1) == "A")
        #expect(text.part(2) == "B")
        #expect(text.part(nil) == "A\n\nB")
        #expect(text.part(5) == "A\n\nB")
        let v1: TextResolve = try decode(#"{"code":"T","body":"Целиком"}"#)
        #expect(v1.parts == nil)
        #expect(v1.part(2) == "Целиком")
    }
}

@Suite("v2: подписи частей практики")
struct TextPartLabelTests {
    @Test("«Часть 2 из 2», «Продолжаем вчерашнюю практику», без подписи")
    func labels() {
        #expect(TextCard.partLabel(part: 2, partsTotal: 2, continues: false) == "Часть 2 из 2")
        #expect(TextCard.partLabel(part: 1, partsTotal: 1, continues: true) == "Продолжаем вчерашнюю практику")
        #expect(TextCard.partLabel(part: 1, partsTotal: 1, continues: false) == nil)
        #expect(TextCard.partLabel(part: nil, partsTotal: nil, continues: false) == nil)
    }
}

@Suite("v2: ViewModel'и")
@MainActor
struct ContentV2ViewModelTests {

    private var activeEnrollment: [EnrollmentSummary] {
        let json = #"[{"enrollment_id":1,"module":"ANX","name":"Тревога","status":"active","week":1,"day":2,"mode":"normal"}]"#
        return (try? JSONDecoder().decode([EnrollmentSummary].self, from: Data(json.utf8))) ?? []
    }

    @Test("Блоки отделены от вопросов настройки, программа распознана как v2")
    func todayV2() async throws {
        let mock = MockAPI()
        mock.enrollmentsResult = activeEnrollment
        mock.dayResponse = try decode(MockAPI.morningDayV2JSON)
        let vm = TodayViewModel(api: mock)
        await vm.refresh()
        #expect(vm.isV2)
        #expect(vm.blockSteps.count == 1)
        #expect(vm.intentSteps.isEmpty)
        #expect(vm.textStep?.part == 2)
    }

    @Test("Рефлексия уходит по позициям, пустой первый ответ не сдвигает второй")
    func reflectionsKeepPositions() async throws {
        let mock = MockAPI()
        mock.enrollmentsResult = activeEnrollment
        mock.dayResponse = try decode(MockAPI.eveningDayJSON)
        let vm = TodayViewModel(api: mock)
        await vm.refresh()
        vm.reflections = ["", "ответ на второй", ""]
        _ = await vm.closeDay()
        #expect(mock.lastCloseDayReflection == ["", "ответ на второй", ""])
    }

    @Test("Тест программы: вступление + страница на вопрос, пропуски допустимы")
    func programTestFlow() async {
        let mock = MockAPI()
        let vm = ProgramTestViewModel(eid: 1, api: mock)
        await vm.load()
        #expect(vm.totalPages == 3)
        #expect(vm.question == nil)                    // страница 0 — вступление
        vm.next()
        #expect(vm.question?.id == "T1")
        vm.answers["T1"] = 3
        vm.next()                                      // T2 пропускаем
        #expect(vm.isLastPage)
        await vm.submit()
        #expect(vm.finished == .entry)
        #expect(mock.lastProgramTestAnswers == ["T1": 3])
    }
}
