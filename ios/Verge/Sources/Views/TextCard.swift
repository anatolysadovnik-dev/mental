import SwiftUI

/// Текстовая практика дня — самостоятельная сущность, параллельная аудио (см. `AudioCard`):
/// своя запись в БД (`text_assets`/`text_variants`), свой `day_range`, может быть
/// вместе с аудио дня, вместо него или не быть вовсе.
///
/// Тело приходит целиком с `/text/{code}/resolve` — в отличие от аудио, файла нет.
///
/// Программы v2: практика растянута на пару дней (`day_range` «1-2»). Карточка показывает
/// только сегодняшнюю часть и подписывает её — «Часть 2 из 2» или, если делить нечего,
/// «Продолжаем вчерашнюю практику». Вчерашнюю часть можно развернуть; по умолчанию она свёрнута.
struct TextCard: View {
    let eid: Int
    let code: String
    let title: String?
    /// Сегодняшняя часть (с 1); `nil` — практика без деления (v1), показываем целиком.
    var part: Int? = nil
    var partsTotal: Int? = nil
    var continues: Bool = false
    var previousPart: Int? = nil

    @EnvironmentObject private var language: LanguageStore
    @Environment(\.theme) private var t
    @State private var resolved: TextResolve?
    @State private var isLoading = false
    @State private var errorMessage: String?
    @State private var showPrevious = false

    /// Подпись части: «Часть 2 из 2» / «Продолжаем вчерашнюю практику» / ничего.
    static func partLabel(part: Int?, partsTotal: Int?, continues: Bool) -> String? {
        if continues { return L10n("today.textContinues").text }
        if let part, let total = partsTotal, total > 1 {
            return L10n("today.textPartOf").format(part, total)
        }
        return nil
    }

    var body: some View {
        AccentCard(accent: t.sage) {
            HStack {
                LabelTag(text: L10n("today.text").text, color: t.sage)
                if let label = Self.partLabel(part: part, partsTotal: partsTotal, continues: continues) {
                    LabelTag(text: label, color: t.inkMuted)
                }
                Spacer()
                if isLoading {
                    ProgressView().tint(t.terracotta)
                }
            }

            Text(title ?? code)
                .font(t.font.bodyEmphasized)
                .foregroundStyle(t.ink)

            if let resolved {
                if let previousPart {
                    previousPartView(resolved.part(previousPart))
                }
                ContentText(raw: resolved.part(part), accent: t.sage)
            } else if let errorMessage {
                Text(errorMessage)
                    .font(t.font.caption)
                    .foregroundStyle(t.inkDim)
            }
        }
        .task {
            await load()
        }
    }

    /// Вчерашняя часть — свёрнута по умолчанию, чтобы сегодняшний текст был первым.
    private func previousPartView(_ text: String) -> some View {
        VStack(alignment: .leading, spacing: t.spacing.s) {
            Button {
                Haptics.selection()
                withAnimation(.easeInOut(duration: 0.2)) { showPrevious.toggle() }
            } label: {
                HStack(spacing: t.spacing.xs) {
                    Image(systemName: showPrevious ? "chevron.up" : "chevron.down")
                        .font(.system(size: 10, weight: .medium))
                        .accessibilityHidden(true)
                    Text("today.textPrevious")
                        .font(t.font.caption)
                }
                .foregroundStyle(t.inkMuted)
            }
            .buttonStyle(.plain)
            .accessibilityValue(Text(showPrevious ? "a11y.expanded" : "a11y.collapsed"))

            if showPrevious {
                ContentText(raw: text, accent: t.sage, color: t.inkMuted)
                Divider().foregroundStyle(t.border)
            }
        }
    }

    private func load() async {
        isLoading = true
        defer { isLoading = false }
        do {
            resolved = try await RidgeAPI.shared.resolveText(code: code, lang: language.current.rawValue)
        } catch {
            errorMessage = L10n("error.notFound").text
        }
    }
}

#Preview {
    TextCard(eid: 1, code: "TEXT_ANX_W1_T1", title: "Как проявляется моя тревога",
             part: 2, partsTotal: 2, previousPart: 1)
        .padding()
        .environmentObject(LanguageStore.shared)
        .environment(\.theme, .warm)
        .background(Theme.warm.paper)
}
