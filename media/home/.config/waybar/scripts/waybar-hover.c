#include <gtk/gtk.h>
#include <gmodule.h>

#define HOVER_DELAY_MS 110
#define HOVER_BINDING "waybar-island-hover"

typedef struct {
    const gchar *panel;
    guint timeout;
} HoverBinding;

static const gchar *panel_for_name(const gchar *name) {
    static const struct {
        const gchar *widget;
        const gchar *panel;
    } routes[] = {
        {"network", "wifi"},
        {"battery", "battery"},
        {"bluetooth", "bluetooth"},
        {"pulseaudio", "audio"},
        {"backlight", "brightness"},
        {"language", "layout"},
        {"custom-notifications", "notifications"},
        {"custom-microphone", "audio"},
        {"custom-cliphist", "clipboard"},
        {"custom-control-center", "controls"},
    };

    for (guint index = 0; index < G_N_ELEMENTS(routes); index++) {
        if (g_strcmp0(name, routes[index].widget) == 0)
            return routes[index].panel;
    }
    return NULL;
}

static void cancel_open(HoverBinding *binding) {
    if (binding->timeout) {
        g_source_remove(binding->timeout);
        binding->timeout = 0;
    }
}

static void free_binding(gpointer data) {
    HoverBinding *binding = data;
    cancel_open(binding);
    g_free(binding);
}

static gboolean open_island(gpointer data) {
    HoverBinding *binding = data;
    binding->timeout = 0;
    const gchar *script = g_getenv("WAYBAR_HOVER_SCRIPT");
    if (script) {
        gchar *args[] = {"python3", (gchar *)script, "show", (gchar *)binding->panel, NULL};
        GError *error = NULL;
        if (!g_spawn_async(NULL, args, NULL, G_SPAWN_SEARCH_PATH, NULL, NULL, NULL, &error)) {
            g_warning("Waybar hover could not open %s: %s", binding->panel, error->message);
            g_clear_error(&error);
        }
    }
    return G_SOURCE_REMOVE;
}

static void highlight_custom(GtkWidget *widget, gboolean active) {
    GtkWidget *child = gtk_bin_get_child(GTK_BIN(widget));
    if (!child) return;
    GtkStyleContext *style = gtk_widget_get_style_context(child);
    if (active)
        gtk_style_context_add_class(style, "island-hover");
    else
        gtk_style_context_remove_class(style, "island-hover");
}

static gboolean entered(GtkWidget *widget, GdkEventCrossing *event, gpointer data) {
    HoverBinding *binding = data;
    if (event->mode == GDK_CROSSING_NORMAL && event->detail != GDK_NOTIFY_INFERIOR) {
        highlight_custom(widget, TRUE);
        cancel_open(binding);
        if (*binding->panel)
            binding->timeout = g_timeout_add(HOVER_DELAY_MS, open_island, binding);
    }
    return FALSE;
}

static void unmapped(GtkWidget *widget, gpointer data) {
    highlight_custom(widget, FALSE);
    cancel_open(data);
}

static gboolean left(GtkWidget *widget, GdkEventCrossing *event, gpointer data) {
    if (event->detail != GDK_NOTIFY_INFERIOR)
        unmapped(widget, data);
    return FALSE;
}

static const gchar *panel_for_module(GtkWidget *child) {
    if (!child)
        return NULL;

    const gchar *panel = panel_for_name(gtk_widget_get_name(child));
    if (panel || !GTK_IS_BOX(child))
        return panel;

    // A plain custom module puts its name on the label inside the icon box.
    GList *children = gtk_container_get_children(GTK_CONTAINER(child));
    for (GList *item = children; item && !panel; item = item->next)
        panel = panel_for_name(gtk_widget_get_name(GTK_WIDGET(item->data)));
    g_list_free(children);
    return panel;
}

static gboolean widget_mapped(GSignalInvocationHint *hint, guint count,
                              const GValue *values, gpointer data) {
    (void)hint;
    (void)count;
    (void)data;
    GtkWidget *widget = g_value_get_object(&values[0]);
    if (!GTK_IS_EVENT_BOX(widget) || g_object_get_data(G_OBJECT(widget), HOVER_BINDING))
        return TRUE;

    const gchar *panel = panel_for_module(gtk_bin_get_child(GTK_BIN(widget)));
    if (!panel)
        return TRUE;

    HoverBinding *binding = g_new0(HoverBinding, 1);
    binding->panel = panel;
    g_object_set_data_full(G_OBJECT(widget), HOVER_BINDING, binding, free_binding);
    gtk_widget_add_events(widget, GDK_ENTER_NOTIFY_MASK | GDK_LEAVE_NOTIFY_MASK);
    g_signal_connect(widget, "enter-notify-event", G_CALLBACK(entered), binding);
    g_signal_connect(widget, "leave-notify-event", G_CALLBACK(left), binding);
    g_signal_connect(widget, "unmap", G_CALLBACK(unmapped), binding);
    return TRUE;
}

G_MODULE_EXPORT void gtk_module_init(gint *argc, gchar ***argv) {
    (void)argc;
    (void)argv;
    if (g_strcmp0(g_get_prgname(), "waybar") != 0 || !g_getenv("WAYBAR_HOVER_SCRIPT"))
        return;

    gpointer widget_class = g_type_class_ref(GTK_TYPE_WIDGET);
    guint map_signal = g_signal_lookup("map", GTK_TYPE_WIDGET);
    if (map_signal)
        g_signal_add_emission_hook(map_signal, 0, widget_mapped, NULL, NULL);
    g_type_class_unref(widget_class);
}
