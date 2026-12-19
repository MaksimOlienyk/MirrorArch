#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/desktop/state/FocusState.hpp>
#include <hyprland/src/desktop/state/WindowState.hpp>
#include <hyprland/src/desktop/history/WindowHistoryTracker.hpp>
#include <hyprland/src/desktop/view/window/Window.hpp>
#include <hyprland/src/desktop/view/window/WindowEffectsController.hpp>
#include <hyprland/src/layout/algorithm/Algorithm.hpp>
#include <hyprland/src/layout/algorithm/tiled/scrolling/ScrollingAlgorithm.hpp>
#include <hyprland/src/layout/target/Target.hpp>
#include <hyprland/src/managers/eventLoop/EventLoopManager.hpp>
#include <hyprland/src/managers/fullscreen/FullscreenController.hpp>
#include <hyprland/src/output/Monitor.hpp>
#include <hyprland/src/render/Renderer.hpp>
#include <hyprland/src/render/transformer/TransformerList.hpp>
#include <algorithm>
#include <chrono>
#include <format>
#include <stdexcept>

namespace {
using namespace Layout::Tiled;

std::string buildAbi() {
    const auto majorMinor = [](std::string_view version) {
        return version.substr(0, version.rfind('.'));
    };
    return std::format("{}_aq_{}_hu_{}_hg_{}_hc_{}_hlg_{}", GIT_COMMIT_HASH, majorMinor(AQUAMARINE_VERSION),
                       majorMinor(HYPRUTILS_VERSION), majorMinor(HYPRGRAPHICS_VERSION),
                       majorMinor(HYPRCURSOR_VERSION), majorMinor(HYPRLANG_VERSION));
}

struct DragPreview {
    PHLWINDOWREF selected;
    PHLWORKSPACEREF workspace;
    PHLMONITORREF monitor;
    std::vector<PHLWINDOWREF> windows;
    SP<CEventLoopTimer> timer;
    Time::steady_tp started;
    double from = 0;
    double progress = 0;
    bool held = false;

    double amount() const { return progress * progress * (3 - 2 * progress); }
    double scale(double target) const { return std::lerp(1.0, target, amount()); }
};

DragPreview preview;

class CDragPreviewTransformer final : public Render::IWindowTransformer {
  public:
    explicit CDragPreviewTransformer(const PHLWINDOW& window) : m_window(window) {}

    bool active() const override {
        const auto window = m_window.lock();
        return window && preview.monitor && preview.workspace && window->m_workspace == preview.workspace.lock() &&
               (preview.held || preview.progress > 0);
    }

    bool allocatesOutputBuffer() const override { return false; }

    CBox transformedExtents(const CBox& box) const override {
        const auto monitor = preview.monitor.lock();
        if (!monitor)
            return box;
        const auto view = placement(monitor);
        return box.copy().translate(-view.anchor).scale(view.scale).translate(view.position);
    }

    CBox sourceBoxForOutput(const CBox& output, const CBox& input) const override {
        const auto monitor = preview.monitor.lock();
        if (!monitor)
            return input;
        const auto view = placement(monitor);
        return output.copy().translate(-view.position).scale(1 / view.scale).translate(view.anchor);
    }

    Render::SWindowTransformBuffer transform(Render::CRenderContext&, const Render::SWindowTransformBuffer& in,
                                             const Render::SWindowTransformContext& context) override {
        const auto monitor = context.monitor.lock();
        if (!monitor || monitor != preview.monitor.lock() || context.standalone || context.renderingSnapshot || !in.framebuffer ||
            context.outputBox.empty())
            return in;

        const auto padding = 1.0 / monitor->m_scale;
        return {.framebuffer = in.framebuffer,
                .box = Render::pixelBoxForLogical(context.outputBox.copy().expand(padding), monitor->m_scale)};
    }

  private:
    struct Placement {
        Vector2D anchor;
        Vector2D position;
        double scale;
    };

    Placement placement(const PHLMONITOR& monitor) const {
        const auto center = monitor->m_size / 2;
        const auto picked = preview.selected.lock();
        const auto window = m_window.lock();
        constexpr double pickedScale = 0.75;
        constexpr double neighborScale = 1.6 / 3.0;
        if (!picked || !window)
            return {center, center, preview.scale(neighborScale)};

        const auto pickedBox = picked->getFullWindowBoundingBox();
        const auto pickedCenter = pickedBox.middle().x - monitor->m_position.x;
        const auto pickedPosition = std::lerp(pickedCenter, center.x, preview.amount());
        auto anchor = center;
        auto position = center;
        anchor.x = pickedCenter;
        position.x = pickedPosition;
        if (window == picked) {
            position.y -= 9 * preview.amount();
            return {anchor, position, preview.scale(pickedScale)};
        }

        // Anchor neighbors to the selected edges and interpolate when two windows cross during a swap.
        const auto neighborBox = window->getFullWindowBoundingBox();
        const auto distance = neighborBox.middle().x - pickedBox.middle().x;
        const auto halfWidths = std::max(1.0, (pickedBox.w + neighborBox.w) / 2);
        const auto edge = std::clamp(distance / halfWidths, -1.0, 1.0) * pickedBox.w / 2;
        anchor.x += edge;
        position.x += edge * preview.scale(pickedScale);
        return {anchor, position, preview.scale(neighborScale)};
    }

    PHLWINDOWREF m_window;
};

void clearPreview() {
    preview.held = false;
    preview.progress = 0;
    for (const auto& reference : preview.windows) {
        if (const auto window = reference.lock())
            window->effects().transformers()->removeInactive();
    }
    preview.windows.clear();
    if (const auto monitor = preview.monitor.lock())
        g_pHyprRenderer->damageMonitor(monitor);
    preview.selected.reset();
    preview.workspace.reset();
    preview.monitor.reset();
}

void attachPreview(const PHLWINDOW& window) {
    if (!Desktop::View::validMapped(window) || !preview.workspace || window->m_workspace != preview.workspace.lock())
        return;
    auto& transformers = *window->effects().transformers();
    if (!transformers.get<CDragPreviewTransformer>()) {
        transformers.emplace<CDragPreviewTransformer>(window);
        preview.windows.emplace_back(window);
    }
}

void animatePreview(bool held) {
    using namespace std::chrono_literals;
    preview.held = held;
    preview.from = preview.progress;
    preview.started = std::chrono::steady_clock::now();
    if (!preview.timer) {
        preview.timer = makeShared<CEventLoopTimer>(std::nullopt, [](SP<CEventLoopTimer> timer, void*) {
            const auto monitor = preview.monitor.lock();
            if (!monitor || !preview.workspace) {
                clearPreview();
                return;
            }
            const double elapsed = std::chrono::duration<double>(std::chrono::steady_clock::now() - preview.started).count();
            const double step = std::min(elapsed / 0.18, 1.0);
            preview.progress = std::lerp(preview.from, preview.held ? 1.0 : 0.0, step);
            g_pHyprRenderer->damageMonitor(monitor);
            if (step < 1)
                timer->updateTimeout(16ms);
            else if (!preview.held)
                clearPreview();
        }, nullptr);
        g_pEventLoopManager->addTimer(preview.timer);
    }
    preview.timer->updateTimeout(1ms);
}

void beginPreview() {
    const auto window = Desktop::focusState()->window();
    if (!Desktop::View::validMapped(window) || !window->m_workspace || !window->m_monitor)
        return;
    if (preview.workspace.lock() != window->m_workspace || preview.monitor != window->m_monitor)
        clearPreview();
    preview.selected = window;
    preview.workspace = window->m_workspace;
    preview.monitor = window->m_monitor;
    for (const auto& candidate : Desktop::windowState()->windows())
        attachPreview(candidate);
    animatePreview(true);
}

CHyprSignalListener opened;
UP<SEventLoopDoLaterLock> pending;
struct Addition {
    PHLWINDOWREF window;
    WP<SColumnData> active;
};
std::vector<Addition> additions;

SP<SColumnData> columnOf(const PHLWINDOW& window) {
    if (!Desktop::View::validMapped(window) || !window->m_workspace)
        return nullptr;
    const auto space = window->m_workspace->space();
    if (!space || !space->algorithm())
        return nullptr;
    auto* layout = dynamic_cast<CScrollingAlgorithm*>(space->algorithm()->tiledAlgo().get());
    const auto data = layout ? layout->dataFor(window->layoutTarget(), true) : nullptr;
    return data ? data->column.lock() : nullptr;
}

void placeColumn(const SP<SScrollingData>& tape, const SP<SColumnData>& column, const Addition& addition) {
    auto current = tape->idx(column);
    if (current < 0)
        return;
    const auto active = tape->idx(addition.active.lock());
    if (active < 0 || active == current)
        return;
    // Compute the insertion slot after conceptually removing the new column.
    const auto destination = active + 1 - (current < active);
    while (current != destination) {
        const auto next = current + (current < destination ? 1 : -1);
        std::swap(tape->columns[current], tape->columns[next]);
        tape->controller->swapStrips(current, next);
        current = next;
    }
}

void showColumn(SScrollingData& tape, const SP<SColumnData>& column) {
    auto& controller = *tape.controller;
    tape.fitCol(column);
    const double maxOffset = std::max(0.0, tape.maxWidth() - tape.algorithm->usableArea().w);
    controller.setOffset(std::clamp(controller.getOffset(), 0.0, maxOffset));
    tape.recalculate();
}

// A centre drop in Hyprland's scrolling layout normally stacks the two targets.
// Restore the one-target invariant before painting, including after external layout messages.
CHyprSignalListener beforeFrame;
void enforceRow(const PHLMONITOR& monitor) {
    const auto focused = Desktop::focusState()->window();
    for (const auto& window : Desktop::windowState()->windows()) {
        if (!Desktop::View::validMapped(window) || window->m_monitor != monitor ||
            window->isFloating() || !window->m_workspace || !window->m_workspace->visible())
            continue;
        const auto col = columnOf(window);
        if (!col || col->targetDatas.size() < 2)
            continue;
        const auto tape = col->scrollingData.lock();
        if (!tape || !tape->controller || !tape->controller->isPrimaryHorizontal())
            continue;
        const auto idx = tape->idx(col);
        if (idx < 0)
            continue;
        const auto width = col->getColumnWidth();
        while (col->targetDatas.size() > 1) {
            const auto item = col->targetDatas.back();
            const auto target = item->target.lock();
            if (!target)
                break;
            col->remove(target);
            tape->add(static_cast<int>(idx), width)->add(item);
        }
        const auto active = columnOf(focused);
        if (active && active->scrollingData.lock() == tape)
            tape->fitCol(active);
        tape->recalculate(true);
    }
}

// Snap only the new tile. Let its native fade run alongside the tape motion.
void placeForFade(const PHLWINDOW& w) {
    if (w->isFloating() || !columnOf(w) || !w->m_workspace->visible())
        return;
    w->positionAnimation()->warp();
    w->sizeAnimation()->warp();
}

void updateLayout() {
    pending.reset();
    std::vector<SP<SScrollingData>> changed;
    PHLWINDOW newest;
    for (const auto& addition : additions) {
        const auto window = addition.window.lock();
        if (!Desktop::View::validMapped(window))
            continue;
        if (window->m_workspace && window->m_workspace->visible() &&
            window->focusAvailable() && !window->shouldntFocus() && !window->m_ruleApplicator->noFocus().valueOrDefault())
            newest = window;
        const auto column = columnOf(window);
        const auto tape = column ? column->scrollingData.lock() : nullptr;
        if (!tape)
            continue;
        placeColumn(tape, column, addition);
        if (std::ranges::find(changed, tape) == changed.end())
            changed.push_back(tape);
    }
    const auto focus = Desktop::focusState();
    if (newest && newest != focus->window())
        focus->fullWindowFocus(newest, Desktop::FOCUS_REASON_NEW_WINDOW);
    const auto active = columnOf(focus->window());
    const auto activeTape = active ? active->scrollingData.lock() : nullptr;
    for (const auto& tape : changed) {
        const auto anchor = tape == activeTape ? active : tape->columns.front();
        if (anchor == tape->columns.front())
            tape->controller->setOffset(0);
        showColumn(*tape, anchor);
    }
    for (const auto& addition : additions) {
        if (const auto w = addition.window.lock(); Desktop::View::validMapped(w))
            placeForFade(w);
    }
    additions.clear();
}

void windowOpened(const PHLWINDOW& window) {
    if (preview.held)
        attachPreview(window);
    Addition addition{window, {}};
    // The compositor may already have focused the newly mapped window.
    // Capture the preceding active column now, before another window can open.
    const auto fresh = columnOf(window);
    if (window->m_workspace) {
        const auto history = Desktop::History::windowTracker()->historyForWorkspace(window->m_workspace);
        for (auto it = history.rbegin(); it != history.rend(); ++it) {
            if (it->lock() == window)
                continue;
            const auto col = columnOf(it->lock());
            if (!col || col == fresh)
                continue;
            addition.active = col;
            break;
        }
    }
    additions.push_back(addition);
    if (!pending)
        pending = g_pEventLoopManager->doLaterLock(updateLayout);
}

int resize(bool right) {
    const auto window = Desktop::focusState()->window();
    const auto column = columnOf(window);
    const auto tape = column ? column->scrollingData.lock() : nullptr;
    if (!tape || Fullscreen::controller()->hasFullscreen(window->m_workspace))
        return 0;
    auto& controller = *tape->controller;
    const auto area = tape->algorithm->usableArea();
    const auto index = tape->idx(column);
    if (index < 0 || area.w <= 0)
        return 0;
    const auto visible = [&](int64_t i) {
        if (i < 0 || static_cast<size_t>(i) >= tape->columns.size())
            return false;
        const double start = controller.calculateStripStart(i, area) - controller.getOffset();
        const double end = start + controller.calculateStripSize(i, area);
        return std::min(end, area.w) - std::max(start, 0.0) >= 1;
    };
    const bool hasLeft = visible(index - 1), hasRight = visible(index + 1);
    // A column can cover the whole viewport. Keep the inward-facing edge
    // available so the next keypress can shrink it again.
    const bool moveRightEdge = hasLeft || hasRight ? hasRight && (right || !hasLeft) : index == 0;
    const float delta = static_cast<float>((right == moveRightEdge ? 40 : -40) / area.w);
    const float oldWidth = column->getColumnWidth();
    const float width = std::clamp(oldWidth + delta, 0.1F, 1.F);
    column->setColumnWidth(width);
    if (!moveRightEdge)
        controller.setOffset(controller.getOffset() + (width - oldWidth) * area.w);
    showColumn(*tape, column);
    return 0;
}
}

APICALL EXPORT std::string PLUGIN_API_VERSION() { return HYPRLAND_API_VERSION; }

APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE handle) {
    // An unloaded plugin can leave the inline client hash cached by the dynamic linker.
    const std::string_view serverAbi = __hyprland_api_get_hash();
    const auto clientAbi = buildAbi();
    if (serverAbi != clientAbi)
        throw std::runtime_error(std::format("Window strip ABI mismatch: Hyprland {}, plugin {}", serverAbi, clientAbi));
    if (!HyprlandAPI::addLuaFunction(handle, "history_strip", "left", [](lua_State*) { return resize(false); }) ||
        !HyprlandAPI::addLuaFunction(handle, "history_strip", "right", [](lua_State*) { return resize(true); }) ||
        !HyprlandAPI::addLuaFunction(handle, "history_strip", "begin_preview", [](lua_State*) { beginPreview(); return 0; }) ||
        !HyprlandAPI::addLuaFunction(handle, "history_strip", "end_preview", [](lua_State*) { if (preview.held) animatePreview(false); return 0; }))
        throw std::runtime_error("Could not register window-strip shortcuts");
    Desktop::History::windowTracker();
    beforeFrame = Event::bus()->m_events.render.preChecks.listen(enforceRow);
    opened = Event::bus()->m_events.window.openLate.listen(windowOpened);
    return {"history-strip", "Open new columns immediately to the right of the active column", "local", "1.13"};
}

APICALL EXPORT void PLUGIN_EXIT() {
    if (preview.timer) {
        g_pEventLoopManager->removeTimer(preview.timer);
        preview.timer.reset();
    }
    clearPreview();
    beforeFrame.reset();
    opened.reset();
    pending.reset();
    additions.clear();
}
