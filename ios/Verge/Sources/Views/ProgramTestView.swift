import SwiftUI

/// Тест программы v2 (стандарт VERGE 2.0 §7): входной — перед неделей 1, финальный —
/// после недели 6. Вопросы одни и те же, это самоотчёт об опыте, а не диагностика:
/// баллов и выводов нет, в дневник ответы не попадают. Отвечать можно не на все вопросы.
///
/// Экраны: вступление (+ блоки «до старта» / «после программы») → вопросы по одному →
/// подтверждение.
struct ProgramTestView: View {
    let eid: Int
    let onFinish: () -> Void

    @StateObject private var vm: ProgramTestViewModel
    @Environment(\.theme) private var t
    @Environment(\.dismiss) private var dismiss

    init(eid: Int, api: RidgeAPIProtocol = RidgeAPI.shared, onFinish: @escaping () -> Void) {
        self.eid = eid
        self.onFinish = onFinish
        _vm = StateObject(wrappedValue: ProgramTestViewModel(eid: eid, api: api))
    }

    var body: some View {
        NavigationStack {
            ZStack {
                t.paper.ignoresSafeArea()
                if let done = vm.finished {
                    doneScreen(done)
                } else {
                    questionnaire
                }
            }
            .navigationTitle(Text(vm.test?.kind == .final ? "programTest.finalTitle" : "programTest.entryTitle"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                if vm.finished == nil {
                    ToolbarItem(placement: .cancellationAction) {
                        Button("common.cancel") { dismiss() }
                    }
                }
            }
        }
        .task { await vm.load() }
        .interactiveDismissDisabled(vm.finished != nil)
    }

    private var questionnaire: some View {
        VStack(spacing: 0) {
            ProgressDashes(total: max(vm.totalPages, 1), current: vm.page + 1)
                .padding(.horizontal, t.spacing.xl)
                .padding(.top, t.spacing.m)

            ScrollView {
                VStack(alignment: .leading, spacing: t.spacing.xl) {
                    if let error = vm.error {
                        ErrorBanner(error: error) { Task { await vm.load() } }
                    }
                    if vm.isLoading && vm.test == nil {
                        ProgressView().tint(t.terracotta).frame(maxWidth: .infinity, minHeight: 200)
                    } else if let test = vm.test {
                        if let question = vm.question {
                            questionBlock(question, scale: test.scale)
                        } else {
                            intro(test)
                        }
                    }
                }
                .padding(t.spacing.xl)
            }

            bottomBar
        }
    }

    private func intro(_ test: ProgramTest) -> some View {
        VStack(alignment: .leading, spacing: t.spacing.l) {
            if let title = test.title {
                Text(title)
                    .font(t.font.displaySerif(24))
                    .foregroundStyle(t.ink)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let intro = test.intro, !intro.isEmpty {
                ContentText(raw: intro)
            }
            InlineSerifQuote(text: L10n("programTest.note").text)
            if test.kind == .entry {
                ForEach(Array(test.blocks.enumerated()), id: \.offset) { index, block in
                    blockCard(block).staggerIn(index: index)
                }
            }
        }
    }

    private func questionBlock(_ question: ProgramTestQuestion, scale: [String]) -> some View {
        VStack(alignment: .leading, spacing: t.spacing.l) {
            LabelTag(text: L10n("programTest.questionOf").format(vm.questionIndex + 1, vm.questionCount),
                     color: t.terracotta)
            Text(question.text)
                .font(t.font.titleS)
                .foregroundStyle(t.ink)
                .fixedSize(horizontal: false, vertical: true)
            VStack(spacing: t.spacing.s) {
                ForEach(Array(scale.enumerated()), id: \.offset) { index, option in
                    ChoiceCard(text: option, isSelected: vm.answers[question.id] == index) {
                        vm.answers[question.id] = index
                    }
                }
            }
        }
    }

    private func blockCard(_ block: ContentBlock) -> some View {
        ContentCard(label: block.title ?? L10n("today.block").text,
                    title: nil,
                    text: block.text,
                    accent: t.dustyBlue,
                    icon: "text.quote",
                    textStyle: .system)
    }

    private var bottomBar: some View {
        HStack(spacing: t.spacing.m) {
            if vm.page > 0 {
                GhostButton(title: "common.back", icon: "chevron.left") { vm.previous() }
                    .frame(maxWidth: 140)
            }
            AccentButton(title: vm.isLastPage ? "programTest.submit" : "common.next",
                         isLoading: vm.isSubmitting,
                         isDisabled: vm.test == nil) {
                if vm.isLastPage {
                    Task { await vm.submit() }
                } else {
                    vm.next()
                }
            }
        }
        .padding(.horizontal, t.spacing.xl)
        .padding(.vertical, t.spacing.l)
        .background(t.paper)
        .overlay(alignment: .top) { Divider().foregroundStyle(t.border) }
    }

    private func doneScreen(_ kind: ProgramTestKind) -> some View {
        ScrollView {
            VStack(alignment: .leading, spacing: t.spacing.xl) {
                Image(systemName: kind == .final ? "flag.checkered" : "sunrise")
                    .font(.system(size: 38, weight: .light))
                    .foregroundStyle(t.terracotta)
                    .accessibilityHidden(true)
                Text(kind == .final ? "programTest.finalDone" : "programTest.entryDone")
                    .font(t.font.titleM)
                    .foregroundStyle(t.ink)
                Text(kind == .final ? "programTest.finalDoneBody" : "programTest.entryDoneBody")
                    .font(t.font.body)
                    .foregroundStyle(t.inkMuted)
                    .fixedSize(horizontal: false, vertical: true)
                if kind == .final, let blocks = vm.test?.blocks {
                    ForEach(Array(blocks.enumerated()), id: \.offset) { index, block in
                        blockCard(block).staggerIn(index: index)
                    }
                }
                AccentButton(title: "common.continue") {
                    onFinish()
                    dismiss()
                }
            }
            .padding(t.spacing.xl)
        }
    }
}

@MainActor
final class ProgramTestViewModel: ObservableObject {
    @Published private(set) var test: ProgramTest?
    @Published var answers: [String: Int] = [:]
    /// Страница 0 — вступление, дальше по вопросу на страницу.
    @Published var page = 0
    @Published private(set) var finished: ProgramTestKind?
    @Published private(set) var isLoading = false
    @Published private(set) var isSubmitting = false
    @Published var error: APIError?

    private let eid: Int
    private let api: RidgeAPIProtocol

    init(eid: Int, api: RidgeAPIProtocol = RidgeAPI.shared) {
        self.eid = eid
        self.api = api
    }

    var questionCount: Int { test?.questions.count ?? 0 }
    var totalPages: Int { 1 + questionCount }
    var isLastPage: Bool { page >= totalPages - 1 }
    var questionIndex: Int { page - 1 }

    var question: ProgramTestQuestion? {
        guard let list = test?.questions, page > 0, list.indices.contains(page - 1) else { return nil }
        return list[page - 1]
    }

    func next() { if !isLastPage { page += 1 } }
    func previous() { if page > 0 { page -= 1 } }

    func load() async {
        guard test == nil else { return }
        isLoading = true
        error = nil
        defer { isLoading = false }
        do {
            test = try await api.programTest(eid: eid)
        } catch let e as APIError {
            error = e
        } catch {
            self.error = .server(status: 0, message: error.localizedDescription)
        }
    }

    func submit() async {
        guard !isSubmitting, let kind = test?.kind else { return }
        isSubmitting = true
        error = nil
        defer { isSubmitting = false }
        do {
            _ = try await api.submitProgramTest(eid: eid, answers: answers)
            finished = kind
            Haptics.success()
        } catch let e as APIError {
            error = e
            Haptics.error()
        } catch {
            self.error = .server(status: 0, message: error.localizedDescription)
        }
    }
}

#Preview {
    ProgramTestView(eid: 1, api: MockAPI()) {}
        .environment(\.theme, .warm)
}
