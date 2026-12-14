import SwiftUI

/// Задание дня программы v2 (стандарт VERGE 2.0): два шага — первый обычно помогает
/// выбрать материал из опыта, второй — сделать с ним конкретное действие.
///
/// Для программ v1 используется `ContentCard` с `text` + `subtasks`; эта карточка
/// показывается, только когда бэкенд прислал `task.steps`.
struct TaskStepsCard: View {
    let steps: [TaskStepItem]

    @Environment(\.theme) private var t

    var body: some View {
        HStack(alignment: .top, spacing: t.spacing.m) {
            RoundedRectangle(cornerRadius: 1.5)
                .fill(t.sage)
                .frame(width: 3)
                .accessibilityHidden(true)

            VStack(alignment: .leading, spacing: t.spacing.m) {
                HStack(spacing: t.spacing.s) {
                    Image(systemName: "checkmark.square")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(t.sage)
                        .accessibilityHidden(true)
                    LabelTag(text: L10n("today.task").text, color: t.sage)
                }

                ForEach(Array(steps.enumerated()), id: \.offset) { index, step in
                    VStack(alignment: .leading, spacing: t.spacing.xs) {
                        Text(L10n("today.taskStep").format(index + 1)
                             + (step.title.map { " " + $0 } ?? ""))
                            .font(t.font.bodyEmphasized)
                            .foregroundStyle(t.ink)
                            .fixedSize(horizontal: false, vertical: true)
                        ContentText(raw: step.text, accent: t.sage, font: t.font.body)
                    }
                    .accessibilityElement(children: .combine)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        // то же оформление, что у ContentCard: подложка, скругление, тонкая рамка
        .padding(t.spacing.l)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(t.surface)
        .clipShape(RoundedRectangle(cornerRadius: t.corners.card))
        .overlay(
            RoundedRectangle(cornerRadius: t.corners.card)
                .strokeBorder(t.border, lineWidth: 0.5)
        )
    }
}

#Preview {
    TaskStepsCard(steps: [
        TaskStepItem(title: "Вспомните два случая тревоги", text: "Для каждого коротко напишите, как вы её чувствовали."),
        TaskStepItem(title: nil, text: "Назовите одно сходство или различие."),
    ])
    .padding()
    .environment(\.theme, .warm)
    .background(Theme.warm.paper)
}
