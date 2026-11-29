#include "watch_app.h"
#include "watch_dashboard.h"
#include "watch_sos.h"
#include <climits>
#include <esp_heap_caps.h>
#include <vector>

#if defined(__GNUC__) && __GNUC__ >= 12
#pragma GCC optimize ("Oz")
#endif

namespace {
enum class WatchPage : uint8_t {
  Home, Chat, Statistics, Menu, Reminders, IncidentMenu, Settings, Theme, Language, Sos,
  Upcoming, AlertHistory, Incidents, Pending, Resolved, Orders
};
enum class Icon : uint8_t { None, Bell, Mic, Chart, Grid, Package, Hourglass, Check, Report, Settings, Clock, Globe };
enum class UiLanguage : uint8_t { Spanish, English };

struct UiLabel {
  const char *spanish;
  const char *english;
};

UiLanguage uiLanguage = UiLanguage::Spanish;
bool languageSaveError = false;

const char *uiText(UiLabel label) {
  return uiLanguage == UiLanguage::English ? label.english : label.spanish;
}

constexpr UiLabel talkText{"Hablar", "Speak"};
constexpr UiLabel chatText{"Chat de voz", "Voice chat"};
constexpr UiLabel backText{"< Atrás", "< Back"};
constexpr UiLabel upcomingText{"Próximos avisos", "Upcoming alerts"};
constexpr UiLabel statisticsText{"Estadística", "Statistics"};
constexpr UiLabel moreText{"Más", "More"};
constexpr UiLabel remindersText{"Recordatorios", "Reminders"};
constexpr UiLabel incidentsText{"Incidencias", "Incidents"};
constexpr UiLabel ordersText{"Pedidos enviados", "Sent orders"};
constexpr UiLabel settingsText{"Ajustes", "Settings"};
constexpr UiLabel themeText{"Tema", "Theme"};
constexpr UiLabel languageText{"Idioma", "Language"};
constexpr UiLabel sosText{"SOS por voz", "Voice SOS"};
constexpr UiLabel syncText{"Actualizar", "Refresh"};
constexpr UiLabel notSyncedText{"Sin sincronizar", "Not synced"};

constexpr char uiPreferences[] = "nanoteam-ui";
constexpr char themePreference[] = "tema";
constexpr char languagePreference[] = "idioma";

WatchPage watchPage = WatchPage::Home;
unsigned watchIndex = 0;
int cardPart = -1;
int detailOffset = 0;
int detailLineCount = 0;
bool navigationGestureTracking = false;
String panelHelp;
bool chatLayoutDirty = true;

constexpr int detailContentTop = 151;
constexpr int detailContentBottom = 343;
constexpr int detailLineHeight = 23;
constexpr int slideTop = 95;
constexpr int slideHeight = 259;

struct NavigationEntry {
  WatchPage page;
  unsigned index;
  int card;
};

NavigationEntry navigation[6];
unsigned navigationDepth = 0;

constexpr uint16_t color16(uint32_t rgb) {
  return ((rgb >> 8) & 0xf800) | ((rgb >> 5) & 0x07e0) | ((rgb >> 3) & 0x001f);
}

struct WatchPalette {
  UiLabel name;
  uint16_t paper, surface, inset, ink, muted, outline, action, onAction;
};

constexpr WatchPalette palettes[] = {
  {{"Luz de día", "Daylight"}, color16(0xfff4db), color16(0xfffdf5), color16(0xe5ebff), color16(0x111824),
   color16(0x253955), color16(0x22344e), color16(0x102e86), RGB565_WHITE},
  {{"Monocromo", "Monochrome"}, RGB565_WHITE, RGB565_WHITE, color16(0xededed), RGB565_BLACK,
   color16(0x262626), color16(0x171717), RGB565_BLACK, RGB565_WHITE},
  {{"Sombra", "Shade"}, color16(0x090e17), color16(0x141e2e), color16(0x1b2a40), color16(0xf6f8ff),
   color16(0xc4d2e7), color16(0xa5b6d5), color16(0xffe86d), color16(0x141913)},
};
constexpr size_t paletteCount = sizeof(palettes) / sizeof(palettes[0]);
uint8_t paletteIndex = 0;

const WatchPalette& palette() { return palettes[paletteIndex]; }

struct ChatBubble {
  std::vector<String> lines;
  int width = 0;
  int height = 0;
};

std::vector<ChatBubble> chatLayout;
int chatContentHeight = 0;

struct PageButton {
  int x, y, width, height;
  UiLabel label;
  WatchPage destination;
  Icon icon = Icon::None;

  bool contains(int tapX, int tapY) const {
    return tapX >= x && tapX < x + width && tapY >= y && tapY < y + height;
  }
};

constexpr PageButton homeUpcoming{20, 91, 370, 116, upcomingText, WatchPage::Upcoming, Icon::Bell};
constexpr PageButton homeChat{20, 219, 370, 144, talkText, WatchPage::Chat, Icon::Mic};
constexpr PageButton homeStatistics{20, 375, 179, 108, statisticsText, WatchPage::Statistics, Icon::Chart};
constexpr PageButton homeMenu{211, 375, 179, 108, moreText, WatchPage::Menu, Icon::Grid};
constexpr PageButton pageBack{20, 20, 108, 54, backText, WatchPage::Home};
constexpr PageButton chatBack{20, 9, 108, 50, backText, WatchPage::Home};
constexpr PageButton chatTalk{20, 433, 370, 51, talkText, WatchPage::Chat};
constexpr PageButton statButtons[] = {
  {20, 93, 370, 89, ordersText, WatchPage::Orders, Icon::Package},
  {20, 193, 370, 91, {"pendientes", "Pending"}, WatchPage::Pending, Icon::Hourglass},
  {20, 295, 370, 91, {"resueltas", "Resolved"}, WatchPage::Resolved, Icon::Check},
};
constexpr PageButton moreButtons[] = {
  {20, 93, 370, 110, remindersText, WatchPage::Reminders, Icon::Bell},
  {20, 214, 370, 129, incidentsText, WatchPage::IncidentMenu, Icon::Report},
  {20, 354, 370, 129, settingsText, WatchPage::Settings, Icon::Settings},
};
constexpr PageButton reminderButtons[] = {
  {20, 93, 370, 145, {"Próximos", "Upcoming"}, WatchPage::Upcoming, Icon::Clock},
  {20, 250, 370, 136, {"Historial", "History"}, WatchPage::AlertHistory, Icon::Bell},
};
constexpr PageButton incidentButtons[] = {
  {20, 93, 370, 122, {"Todas", "All"}, WatchPage::Incidents, Icon::Report},
  {20, 227, 370, 122, {"Pendientes", "Pending"}, WatchPage::Pending, Icon::Hourglass},
  {20, 361, 370, 122, {"Resueltas", "Resolved"}, WatchPage::Resolved, Icon::Check},
};
constexpr PageButton settingsButtons[] = {
  {20, 93, 370, 115, themeText, WatchPage::Theme, Icon::Settings},
  {20, 226, 370, 115, languageText, WatchPage::Language, Icon::Globe},
  {20, 359, 370, 124, sosText, WatchPage::Sos, Icon::Bell},
};
constexpr PageButton languageButtons[] = {
  {20, 93, 370, 145, {"Español", "Español"}, WatchPage::Language},
  {20, 250, 370, 145, {"English", "English"}, WatchPage::Language},
};
constexpr PageButton previousItem{20, 368, 147, 55, {"< Anterior", "< Previous"}, WatchPage::Home};
constexpr PageButton nextItem{243, 368, 147, 55, {"Siguiente >", "Next >"}, WatchPage::Home};
constexpr PageButton panelSync{20, 434, 370, 50, syncText, WatchPage::Home};
constexpr PageButton openCard{20, 434, 179, 50, {"Ver ficha", "View details"}, WatchPage::Home};
constexpr PageButton listSync{211, 434, 179, 50, syncText, WatchPage::Home};
constexpr PageButton alertSpeech{20, 434, 370, 50, {"Escuchar descripción", "Read aloud"}, WatchPage::Home};
constexpr PageButton closeHelp{20, 428, 370, 56, {"Entendido", "Got it"}, WatchPage::Home};
constexpr PageButton sosLearn{20, 350, 370, 63, {"Aprender frase", "Learn phrase"}, WatchPage::Sos};
constexpr PageButton sosToggle{20, 422, 370, 61, {"Activar escucha", "Enable listening"}, WatchPage::Sos};
constexpr PageButton sosClose{20, 408, 370, 75, {"Cerrar simulación", "Close simulation"}, WatchPage::Home};

void drawPageText(const String& text, int x, int y, uint16_t color, int size = 2);
void drawDashboardButton(const PageButton& button, bool accent = false);
void drawTile(const PageButton& button, bool accent, int value = -2);
String fitText(const String& text, int limit);
void drawDashboardStatus();
void renderDashboard();
void presentWatchPage();
bool beginPageTransition(int direction);

class ScrollCanvas : public Arduino_GFX {
public:
  ScrollCanvas(int width, int height) : Arduino_GFX(width, height) {}

  bool begin(int32_t = GFX_NOT_DEFINED) override {
    pixels = static_cast<uint16_t *>(heap_caps_aligned_alloc(16, width() * height() * sizeof(uint16_t),
                                                           MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    return pixels != nullptr;
  }

  void writePixelPreclipped(int16_t x, int16_t y, uint16_t color) override {
    pixels[y * width() + x] = color;
  }

  void writeFastHLine(int16_t x, int16_t y, int16_t w, uint16_t color) override {
    if (y < 0 || y >= height()) return;
    const int left = max(0, static_cast<int>(x));
    const int right = min(static_cast<int>(width()), x + w);
    if (left < right) std::fill_n(pixels + y * width() + left, right - left, color);
  }

  uint16_t *getFramebuffer() { return pixels; }

private:
  uint16_t *pixels = nullptr;
};

ScrollCanvas *scrollCanvas() {
  static ScrollCanvas canvas(gfx->width(), gfx->height());
  static const bool available = canvas.begin();
  return available ? &canvas : nullptr;
}

void redrawChatViewport();

DashboardView dashboardView(WatchPage page) {
  switch (page) {
    case WatchPage::Home: return DashboardView::Home;
    case WatchPage::Statistics: return DashboardView::Statistics;
    case WatchPage::Upcoming: return DashboardView::Upcoming;
    case WatchPage::AlertHistory: return DashboardView::AlertHistory;
    case WatchPage::Incidents: return DashboardView::Incidents;
    case WatchPage::Pending: return DashboardView::Pending;
    case WatchPage::Resolved: return DashboardView::Resolved;
    case WatchPage::Orders: return DashboardView::Orders;
    default: return DashboardView::None;
  }
}

bool isCarousel(WatchPage page) {
  return page >= WatchPage::Upcoming;
}

void setWatchPage(WatchPage page, unsigned index, int part) {
  if (watchPage == WatchPage::Sos && page != WatchPage::Sos) cancelWatchSosTraining();
  watchPage = page;
  languageSaveError = false;
  watchIndex = index;
  cardPart = part;
  detailOffset = 0;
  panelHelp = "";
  selectWatchDashboard(dashboardView(page), index);
}

void rememberWatchPage() {
  if (navigationDepth < sizeof(navigation) / sizeof(navigation[0]))
    navigation[navigationDepth++] = {watchPage, watchIndex, cardPart};
}

void changePage(WatchPage page, unsigned index = UINT_MAX) {
  if (page != WatchPage::Chat) beginPageTransition(1);
  rememberWatchPage();
  setWatchPage(page, index == UINT_MAX ? firstCachedDashboardIndex(dashboardView(page)) : index, -1);
  if (page == WatchPage::Chat) chatScrollOffset = 0;
  presentWatchPage();
}

void returnToParent() {
  if (navigationDepth == 0) return;
  const auto previous = navigation[--navigationDepth];
  if (previous.page != WatchPage::Chat) beginPageTransition(-1);
  setWatchPage(previous.page, previous.index, previous.card);
  if (isCarousel(previous.page) && watchDashboard().status == DashboardStatus::MissingPage)
    setWatchPage(previous.page, firstCachedDashboardIndex(dashboardView(previous.page)), -1);
  presentWatchPage();
}
}  // namespace

void loadWatchUiSettings() {
  if (!preferences.begin(uiPreferences, true)) return;
  const uint8_t savedTheme = preferences.getUChar(themePreference, 0);
  const uint8_t savedLanguage = preferences.getUChar(languagePreference, 0);
  preferences.end();
  if (savedTheme < paletteCount) paletteIndex = savedTheme;
  if (savedLanguage == static_cast<uint8_t>(UiLanguage::English)) uiLanguage = UiLanguage::English;
}

uint16_t uiColorBackground() {
  return palette().paper;
}

uint16_t uiColorHeader() {
  return palette().paper;
}

uint16_t uiColorPanel() {
  return palette().surface;
}

uint16_t uiColorUserBubble() {
  return palette().action;
}

uint16_t uiColorReplyBubble() {
  return palette().inset;
}

uint16_t uiColorBubbleShadow() {
  return gfx->color565(6, 15, 12);
}

uint16_t uiColorAccentBlue() {
  return gfx->color565(79, 190, 255);
}

uint16_t uiColorAccentPink() {
  return gfx->color565(236, 125, 255);
}

uint16_t uiColorMutedText() {
  return palette().muted;
}

void drawChatBackdrop() {
  // Keep the conversation background flat.  The display renders many thin
  // horizontal primitives with visible banding, especially around bubbles.
  gfx->fillRect(
    0,
    CHAT_AREA_TOP,
    gfx->width(),
    gfx->height() - CHAT_AREA_TOP - CHAT_AREA_BOTTOM_MARGIN,
    uiColorBackground()
  );
}

int currentSpeakerVolume() {
  return speakerVolumePercent;
}

String singleLineStatus(const String& text) {
  String value = sanitizeDisplayText(text, false);
  value.replace("\r", " ");
  value.replace("\n", " / ");
  value.trim();
  return trimmedServerMessage(value, 40);
}

void configureSpainTime() {
  if (timeSyncConfigured) {
    return;
  }

  configTzTime(SPAIN_TZ, "pool.ntp.org", "time.google.com", "time.windows.com");
  timeSyncConfigured = true;
  lastRenderedClockMinute = -1;
  USBSerial.println("Hora NTP configurada (Espana)");
}

String currentSpainTimeText() {
  const time_t now = time(nullptr);
  if (now < 1700000000) {
    return "--:--";
  }

  struct tm timeInfo;
  localtime_r(&now, &timeInfo);

  char buffer[6];
  snprintf(buffer, sizeof(buffer), "%02d:%02d", timeInfo.tm_hour, timeInfo.tm_min);
  return String(buffer);
}

enum UiGlyphDecoration {
  UI_GLYPH_NONE,
  UI_GLYPH_ACUTE,
  UI_GLYPH_GRAVE,
  UI_GLYPH_CIRCUMFLEX,
  UI_GLYPH_DIAERESIS,
  UI_GLYPH_TILDE,
  UI_GLYPH_CEDILLA,
};

// The built-in Arduino_GFX font is reliable on this display, but only contains
// ASCII. Keep using it and compose the few Spanish/Catalan marks it lacks.
static int uiNativeTextSize = 1;
static uint16_t uiNativeTextColor = RGB565_WHITE;

bool resolveLatin1Letter(uint8_t value, char& base, UiGlyphDecoration& decoration) {
  decoration = UI_GLYPH_NONE;

  switch (value) {
    case 0x80: base = 'A'; decoration = UI_GLYPH_GRAVE; return true;      // A grave
    case 0x81: base = 'A'; decoration = UI_GLYPH_ACUTE; return true;     // A acute
    case 0x82: base = 'A'; decoration = UI_GLYPH_CIRCUMFLEX; return true;
    case 0x83: base = 'A'; decoration = UI_GLYPH_TILDE; return true;
    case 0x84: base = 'A'; decoration = UI_GLYPH_DIAERESIS; return true;
    case 0x87: base = 'C'; decoration = UI_GLYPH_CEDILLA; return true;
    case 0x88: base = 'E'; decoration = UI_GLYPH_GRAVE; return true;
    case 0x89: base = 'E'; decoration = UI_GLYPH_ACUTE; return true;
    case 0x8A: base = 'E'; decoration = UI_GLYPH_CIRCUMFLEX; return true;
    case 0x8B: base = 'E'; decoration = UI_GLYPH_DIAERESIS; return true;
    case 0x8C: base = 'I'; decoration = UI_GLYPH_GRAVE; return true;
    case 0x8D: base = 'I'; decoration = UI_GLYPH_ACUTE; return true;
    case 0x8E: base = 'I'; decoration = UI_GLYPH_CIRCUMFLEX; return true;
    case 0x8F: base = 'I'; decoration = UI_GLYPH_DIAERESIS; return true;
    case 0x91: base = 'N'; decoration = UI_GLYPH_TILDE; return true;
    case 0x92: base = 'O'; decoration = UI_GLYPH_GRAVE; return true;
    case 0x93: base = 'O'; decoration = UI_GLYPH_ACUTE; return true;
    case 0x94: base = 'O'; decoration = UI_GLYPH_CIRCUMFLEX; return true;
    case 0x95: base = 'O'; decoration = UI_GLYPH_TILDE; return true;
    case 0x96: base = 'O'; decoration = UI_GLYPH_DIAERESIS; return true;
    case 0x99: base = 'U'; decoration = UI_GLYPH_GRAVE; return true;
    case 0x9A: base = 'U'; decoration = UI_GLYPH_ACUTE; return true;
    case 0x9B: base = 'U'; decoration = UI_GLYPH_CIRCUMFLEX; return true;
    case 0x9C: base = 'U'; decoration = UI_GLYPH_DIAERESIS; return true;
    case 0xA0: base = 'a'; decoration = UI_GLYPH_GRAVE; return true;
    case 0xA1: base = 'a'; decoration = UI_GLYPH_ACUTE; return true;
    case 0xA2: base = 'a'; decoration = UI_GLYPH_CIRCUMFLEX; return true;
    case 0xA3: base = 'a'; decoration = UI_GLYPH_TILDE; return true;
    case 0xA4: base = 'a'; decoration = UI_GLYPH_DIAERESIS; return true;
    case 0xA7: base = 'c'; decoration = UI_GLYPH_CEDILLA; return true;
    case 0xA8: base = 'e'; decoration = UI_GLYPH_GRAVE; return true;
    case 0xA9: base = 'e'; decoration = UI_GLYPH_ACUTE; return true;
    case 0xAA: base = 'e'; decoration = UI_GLYPH_CIRCUMFLEX; return true;
    case 0xAB: base = 'e'; decoration = UI_GLYPH_DIAERESIS; return true;
    case 0xAC: base = 'i'; decoration = UI_GLYPH_GRAVE; return true;
    case 0xAD: base = 'i'; decoration = UI_GLYPH_ACUTE; return true;
    case 0xAE: base = 'i'; decoration = UI_GLYPH_CIRCUMFLEX; return true;
    case 0xAF: base = 'i'; decoration = UI_GLYPH_DIAERESIS; return true;
    case 0xB1: base = 'n'; decoration = UI_GLYPH_TILDE; return true;
    case 0xB2: base = 'o'; decoration = UI_GLYPH_GRAVE; return true;
    case 0xB3: base = 'o'; decoration = UI_GLYPH_ACUTE; return true;
    case 0xB4: base = 'o'; decoration = UI_GLYPH_CIRCUMFLEX; return true;
    case 0xB5: base = 'o'; decoration = UI_GLYPH_TILDE; return true;
    case 0xB6: base = 'o'; decoration = UI_GLYPH_DIAERESIS; return true;
    case 0xB9: base = 'u'; decoration = UI_GLYPH_GRAVE; return true;
    case 0xBA: base = 'u'; decoration = UI_GLYPH_ACUTE; return true;
    case 0xBB: base = 'u'; decoration = UI_GLYPH_CIRCUMFLEX; return true;
    case 0xBC: base = 'u'; decoration = UI_GLYPH_DIAERESIS; return true;
    default: return false;
  }
}

String sanitizeDisplayText(const String& input, bool keepLineBreaks) {
  String output = "";
  output.reserve(input.length());

  for (size_t i = 0; i < input.length(); i++) {
    const uint8_t c = (uint8_t)input[i];

    if (c == '\r') {
      continue;
    }

    if (c == '\n') {
      output += keepLineBreaks ? '\n' : ' ';
      continue;
    }

    if (c == '\t') {
      output += ' ';
      continue;
    }

    if (c < 0x80) {
      if (isprint(c) || c == ' ') {
        output += (char)c;
      }
      continue;
    }

    if (c == 0xC3 && (i + 1) < input.length()) {
      char base = '\0';
      UiGlyphDecoration decoration = UI_GLYPH_NONE;
      if (resolveLatin1Letter((uint8_t)input[i + 1], base, decoration)) {
        output += (char)c;
        output += input[i + 1];
        i++;
        continue;
      }
    }

    if (c == 0xC2 && (i + 1) < input.length()) {
      const uint8_t next = (uint8_t)input[i + 1];
      if (next == 0xBF || next == 0xA1 || next == 0xB7) {
        output += (char)c;
        output += input[i + 1];
        i++;
        continue;
      }
      if (next == 0xAC) {
        output += ' ';
        i++;
        continue;
      }
    }

    if (c == 0xE2 && (i + 2) < input.length()) {
      const uint8_t next1 = (uint8_t)input[i + 1];
      const uint8_t next2 = (uint8_t)input[i + 2];
      if (next1 == 0x80) {
        switch (next2) {
          case 0x93:
          case 0x94:
          case 0xA2:
            output += '-';
            i += 2;
            continue;
          case 0x98:
          case 0x99:
            output += '\'';
            i += 2;
            continue;
          case 0x9C:
          case 0x9D:
            output += '"';
            i += 2;
            continue;
          case 0xA6:
            output += "...";
            i += 2;
            continue;
          default:
            break;
        }
      }
    }

    output += '?';
  }

  output.replace("  ", " ");
  return output;
}

void drawUiTextPixel(int x, int y) {
  gfx->fillRect(x, y, uiNativeTextSize, uiNativeTextSize, uiNativeTextColor);
}

void drawUiGlyphDecoration(int x, int y, UiGlyphDecoration decoration) {
  const int scale = uiNativeTextSize;

  switch (decoration) {
    case UI_GLYPH_ACUTE:
      drawUiTextPixel(x + (4 * scale), y);
      drawUiTextPixel(x + (3 * scale), y + scale);
      break;
    case UI_GLYPH_GRAVE:
      drawUiTextPixel(x + (2 * scale), y);
      drawUiTextPixel(x + (3 * scale), y + scale);
      break;
    case UI_GLYPH_CIRCUMFLEX:
      drawUiTextPixel(x + (2 * scale), y);
      drawUiTextPixel(x + scale, y + scale);
      drawUiTextPixel(x + (3 * scale), y + scale);
      break;
    case UI_GLYPH_DIAERESIS:
      drawUiTextPixel(x + scale, y);
      drawUiTextPixel(x + (4 * scale), y);
      break;
    case UI_GLYPH_TILDE:
      drawUiTextPixel(x + scale, y + scale);
      drawUiTextPixel(x + (2 * scale), y);
      drawUiTextPixel(x + (3 * scale), y);
      drawUiTextPixel(x + (4 * scale), y + scale);
      break;
    case UI_GLYPH_CEDILLA:
      drawUiTextPixel(x + (2 * scale), y + (7 * scale));
      drawUiTextPixel(x + (3 * scale), y + (8 * scale));
      break;
    case UI_GLYPH_NONE:
      break;
  }
}

void writeUiBitmapGlyph(const uint8_t rows[7]) {
  const int x = gfx->getCursorX();
  const int y = gfx->getCursorY();
  const int scale = uiNativeTextSize;

  // A space advances by the exact width of the native fixed-width font.
  gfx->write((uint8_t)' ');
  for (int row = 0; row < 7; row++) {
    for (int column = 0; column < 5; column++) {
      if ((rows[row] & (1 << (4 - column))) != 0) {
        drawUiTextPixel(x + (column * scale), y + (row * scale));
      }
    }
  }
}

void printUiText(const String& text) {
  const String safeText = sanitizeDisplayText(text, true);

  for (size_t i = 0; i < safeText.length(); i++) {
    const uint8_t value = (uint8_t)safeText[i];
    if (value < 0x80) {
      gfx->write(value);
      continue;
    }

    if (value == 0xC3 && (i + 1) < safeText.length()) {
      char base = '\0';
      UiGlyphDecoration decoration = UI_GLYPH_NONE;
      if (resolveLatin1Letter((uint8_t)safeText[i + 1], base, decoration)) {
        const int x = gfx->getCursorX();
        const int y = gfx->getCursorY();
        gfx->write((uint8_t)base);
        drawUiGlyphDecoration(x, y, decoration);
        i++;
        continue;
      }
    }

    if (value == 0xC2 && (i + 1) < safeText.length()) {
      const uint8_t next = (uint8_t)safeText[i + 1];
      if (next == 0xBF) {
        // 180-degree rotation of the native 5x7 '?' glyph, used for Spanish '\xC2\xBF'.
        const uint8_t invertedQuestion[7] = {0x04, 0x00, 0x04, 0x0C, 0x10, 0x11, 0x0E};
        writeUiBitmapGlyph(invertedQuestion);
        i++;
        continue;
      }
      if (next == 0xA1) {
        const uint8_t invertedExclamation[7] = {0x04, 0x00, 0x04, 0x04, 0x04, 0x04, 0x04};
        writeUiBitmapGlyph(invertedExclamation);
        i++;
        continue;
      }
      if (next == 0xB7) {
        const uint8_t middleDot[7] = {0x00, 0x00, 0x00, 0x04, 0x00, 0x00, 0x00};
        writeUiBitmapGlyph(middleDot);
        i++;
        continue;
      }
    }

    gfx->write((uint8_t)'?');
  }
}

String formatReminderScheduleText(const String& rawValue) {
  String value = rawValue;
  value.trim();
  if (value.length() == 0) {
    return "";
  }

  if (value.length() >= 16 && value.charAt(4) == '-' && value.charAt(7) == '-') {
    const String year = value.substring(0, 4);
    const String month = value.substring(5, 7);
    const String day = value.substring(8, 10);

    int timeStart = value.indexOf('T');
    if (timeStart < 0) {
      timeStart = value.indexOf(' ');
    }

    if (timeStart >= 0 && (timeStart + 6) <= value.length()) {
      const String hour = value.substring(timeStart + 1, timeStart + 3);
      const String minute = value.substring(timeStart + 4, timeStart + 6);
      return day + "-" + month + "-" + year + " " + hour + ":" + minute;
    }

    return day + "-" + month + "-" + year;
  }

  return sanitizeDisplayText(value, false);
}

int utf8VisibleLength(const String& value) {
  int length = 0;
  for (size_t i = 0; i < value.length(); i++) {
    const uint8_t c = (uint8_t)value[i];
    if ((c & 0xC0) != 0x80) {
      length++;
    }
  }
  return length;
}

int utf8SafePrefixLength(const String& value, int maxChars) {
  if (maxChars <= 0) {
    return 0;
  }

  int visibleChars = 0;
  int index = 0;
  while (index < (int)value.length() && visibleChars < maxChars) {
    const uint8_t c = (uint8_t)value[index];
    int step = 1;
    if ((c & 0xE0) == 0xC0) {
      step = 2;
    } else if ((c & 0xF0) == 0xE0) {
      step = 3;
    } else if ((c & 0xF8) == 0xF0) {
      step = 4;
    }

    if ((index + step) > (int)value.length()) {
      break;
    }

    index += step;
    visibleChars++;
  }

  return index;
}

void drawBatteryIndicator() {
  if (!gfx) return;
  if (uiMode == UI_MODE_CHAT) {
    if (!reminderOverlay.visible && !watchSosDemoVisible()) drawDashboardStatus();
    return;
  }
  const int x = (gfx->width() - BATTERY_WIDGET_WIDTH) / 2;
  const int y = BATTERY_WIDGET_MARGIN;
  gfx->fillRoundRect(x, y, BATTERY_WIDGET_WIDTH, BATTERY_WIDGET_HEIGHT, 12, palette().surface);
  char label[16] = "--%";
  if (batteryPercent >= 0) snprintf(label, sizeof(label), "%d%%%s", batteryPercent, batteryCharging ? "+" : "");
  drawPageText(label, x + 10, y + 6, palette().ink);
}

void drawCenteredLine(const String& text, int centerY, uint16_t color, int textSize) {
  const int width = 6 * textSize * utf8VisibleLength(text);
  drawPageText(text, max(28, (gfx->width() - width) / 2), centerY, color, textSize);
}



void useDefaultTextStyle() {
  gfx->setFont((const GFXfont *)nullptr);
  gfx->setTextSize(1);
  gfx->setTextWrap(false);
  gfx->setTextColor(RGB565_WHITE);
  uiNativeTextSize = 1;
  uiNativeTextColor = RGB565_WHITE;
}

void useUiTextStyle(uint16_t color, int32_t bgColor) {
  gfx->setFont((const GFXfont *)nullptr);
  gfx->setTextSize(2);
  gfx->setTextWrap(false);
  if (bgColor >= 0) {
    gfx->setTextColor(color, (uint16_t)bgColor);
  } else {
    gfx->setTextColor(color);
  }
  uiNativeTextSize = 2;
  uiNativeTextColor = color;
}

void useChatTextStyle(uint16_t color, int32_t bgColor) {
  useUiTextStyle(color, bgColor);
  gfx->setTextSize(CHAT_TEXT_SIZE);
  uiNativeTextSize = CHAT_TEXT_SIZE;
}

int splitTextIntoLines(const String& msg, String lines[], int maxLines, int maxCharsPerLine) {
  int lineCount = 0;
  String current = "";
  String word = "";

  for (size_t i = 0; i < msg.length();) {
    const uint8_t c = (uint8_t)msg[i];

    if (c == ' ' || c == '\n') {
      while (utf8VisibleLength(word) > maxCharsPerLine && lineCount < maxLines) {
        if (current.length() > 0) {
          lines[lineCount++] = current;
          current = "";
          if (lineCount >= maxLines) {
            return lineCount;
          }
        }
        const int prefixLength = utf8SafePrefixLength(word, maxCharsPerLine);
        lines[lineCount++] = word.substring(0, prefixLength);
        word.remove(0, prefixLength);
      }

      if (current.length() == 0) {
        current = word;
      } else if ((utf8VisibleLength(current) + 1 + utf8VisibleLength(word)) <= maxCharsPerLine) {
        current += " " + word;
      } else {
        if (lineCount < maxLines) {
          lines[lineCount++] = current;
        }
        current = word;
      }
      word = "";

      if (c == '\n') {
        if (current.length() > 0 && lineCount < maxLines) {
          lines[lineCount++] = current;
          current = "";
        }
      }
      i++;
    } else {
      int characterLength = 1;
      if ((c & 0xE0) == 0xC0) {
        characterLength = 2;
      } else if ((c & 0xF0) == 0xE0) {
        characterLength = 3;
      } else if ((c & 0xF8) == 0xF0) {
        characterLength = 4;
      }

      if ((i + characterLength) > msg.length()) {
        characterLength = 1;
      }
      word += msg.substring(i, i + characterLength);
      i += characterLength;
    }
  }

  if (word.length() > 0) {
    while (word.length() > maxCharsPerLine && lineCount < maxLines) {
      if (current.length() > 0) {
        lines[lineCount++] = current;
        current = "";
        if (lineCount >= maxLines) {
          return lineCount;
        }
      }
      lines[lineCount++] = word.substring(0, maxCharsPerLine);
      word.remove(0, maxCharsPerLine);
    }

    if (current.length() == 0) {
      current = word;
    } else if ((int)(current.length() + 1 + word.length()) <= maxCharsPerLine) {
      current += " " + word;
    } else {
      if (lineCount < maxLines) {
        lines[lineCount++] = current;
      }
      current = word;
    }
  }

  if (current.length() > 0 && lineCount < maxLines) {
    lines[lineCount++] = current;
  }

  return lineCount;
}

namespace {
String localizePrefix(const String& text, UiLabel prefix) {
  if (uiLanguage == UiLanguage::English && text.startsWith(prefix.spanish))
    return String(prefix.english) + text.substring(strlen(prefix.spanish));
  return text;
}

String localizeSystemMessage(const String& text) {
  if (uiLanguage != UiLanguage::English) return text;

  // The hardware and network modules deliver their status messages in Spanish.
  constexpr UiLabel messages[] = {
    {"Pulsa BOOT para hablar", "Press BOOT to speak"},
    {"Iniciando", "Starting"},
    {"Conectando WiFi", "Connecting to Wi-Fi"},
    {"WiFi OK", "Connected"},
    {"Error WiFi", "Wi-Fi error"},
    {"Configura una WiFi", "Set up Wi-Fi"},
    {"No conecta. Revisa clave", "Check Wi-Fi password"},
    {"Configuracion WiFi", "Wi-Fi setup"},
    {"Escaneando WiFi...", "Scanning for networks..."},
    {"Toca una red", "Tap a network"},
    {"Sin redes", "No networks found"},
    {"Selecciona una red", "Choose a network"},
    {"Conectando...", "Connecting..."},
    {"Clave o WiFi incorrecta", "Wrong network or password"},
    {"Introduce la clave", "Enter the password"},
    {"Usando red guardada", "Using saved network"},
    {"Grabando...", "Recording..."},
    {"Grabacion cancelada", "Recording cancelled"},
    {"Enviando audio...", "Sending audio..."},
    {"Audio enviado", "Audio sent"},
    {"Audio detenido", "Audio stopped"},
    {"Reproduciendo...", "Playing..."},
    {"Reproduciendo respuesta...", "Playing reply..."},
    {"WiFi no conectada", "Wi-Fi disconnected"},
    {"SD no lista", "SD card not ready"},
    {"Audio vacio", "Empty recording"},
    {"Error URL", "Invalid URL"},
    {"Error HTTP", "HTTP error"},
    {"No abre WAV", "Cannot open WAV"},
    {"No guarda audio", "Cannot save audio"},
    {"Audio resp vacio", "Empty audio reply"},
    {"Sin respuesta", "No response"},
    {"JSON invalido", "Invalid JSON"},
    {"Sin reply", "Missing reply"},
    {"Historial eliminado", "History cleared"},
    {"Recordatorio cerrado", "Reminder dismissed"},
    {"PWR cierra recordatorio", "Press PWR to dismiss"},
  };
  for (const auto& message : messages)
    if (text == message.spanish) return message.english;

  if (text.endsWith(" · BOOT reintenta")) {
    if (text.startsWith("Error SD") || text.startsWith("Sin SD")) return "SD card error. Press BOOT";
    return "Audio error. Press BOOT";
  }
  if (text.startsWith("Error SD ")) return "SD card error";
  if (text.startsWith("Volumen ")) return localizePrefix(text, {"Volumen ", "Volume "});
  return localizePrefix(text, {"Audio corto ", "Recording too short "});
}
}  // namespace

void showMessage(const String& msg, uint16_t color, int textSize) {
  gfx->fillScreen(RGB565_BLACK);

  const int maxLines = 6;
  String lines[maxLines];
  const int maxCharsPerLine = (textSize >= 3) ? 12 : 18;
  const String safeMessage = sanitizeDisplayText(localizeSystemMessage(msg), true);
  const int lineCount = splitTextIntoLines(safeMessage, lines, maxLines, maxCharsPerLine);
  const int lineHeight = 22 * textSize;
  const int totalHeight = lineCount * lineHeight;
  int startY = (gfx->height() - totalHeight) / 2;

  if (startY < 50) {
    startY = 50;
  }

  for (int i = 0; i < lineCount; i++) {
    const int y = startY + i * lineHeight;
    drawCenteredLine(lines[i], y, color, textSize);
  }

  drawBatteryIndicator();
}

void addChatMessage(const String& text, bool fromUser) {
  const bool isBrainReply = !fromUser && appState == STATE_UPLOADING && uploadTaskResult.success && uploadTaskResult.reply == text;
  const String visibleText = isBrainReply ? acceptWatchReply(text, uploadTaskResult.hasAudio ? uploadTaskResult.audioPath : String()) : text;
  String message = sanitizeDisplayText(visibleText, true);
  message.trim();
  if (message.length() == 0) {
    return;
  }

  if (chatHistoryCount >= CHAT_HISTORY_MAX) {
    for (int i = 1; i < CHAT_HISTORY_MAX; i++) {
      chatHistory[i - 1] = chatHistory[i];
    }
    chatHistoryCount = CHAT_HISTORY_MAX - 1;
  }

  chatHistory[chatHistoryCount].text = message;
  chatHistory[chatHistoryCount].fromUser = fromUser;
  chatHistoryCount++;
  chatLayoutDirty = true;
  chatScrollOffset = 0;
  saveChatHistory();
}

String encodeChatText(const String& value) {
  String encoded = "";
  encoded.reserve(value.length() + 8);

  for (size_t i = 0; i < value.length(); i++) {
    const char c = value[i];
    if (c == '\\') {
      encoded += "\\\\";
    } else if (c == '\n') {
      encoded += "\\n";
    } else if (c == '\r') {
      encoded += "\\r";
    } else if (c == '\t') {
      encoded += "\\t";
    } else {
      encoded += c;
    }
  }

  return encoded;
}

String decodeChatText(const String& value) {
  String decoded = "";
  decoded.reserve(value.length());

  for (size_t i = 0; i < value.length(); i++) {
    const char c = value[i];
    if (c == '\\' && (i + 1) < value.length()) {
      const char next = value[i + 1];
      if (next == 'n') {
        decoded += '\n';
        i++;
        continue;
      }
      if (next == 'r') {
        decoded += '\r';
        i++;
        continue;
      }
      if (next == 't') {
        decoded += '\t';
        i++;
        continue;
      }
      if (next == '\\') {
        decoded += '\\';
        i++;
        continue;
      }
    }
    decoded += c;
  }

  return decoded;
}

void saveChatHistory() {
  String serialized = "";

  for (int i = 0; i < chatHistoryCount; i++) {
    serialized += (chatHistory[i].fromUser ? 'U' : 'A');
    serialized += '\t';
    serialized += encodeChatText(chatHistory[i].text);
    serialized += '\n';
  }

  preferences.begin(CHAT_PREF_NAMESPACE, false);
  preferences.putString(CHAT_PREF_KEY, serialized);
  preferences.end();
}

void loadChatHistory() {
  chatLayoutDirty = true;
  chatHistoryCount = 0;
  chatScrollOffset = 0;

  preferences.begin(CHAT_PREF_NAMESPACE, true);
  String serialized = preferences.getString(CHAT_PREF_KEY, "");
  preferences.end();

  if (serialized.length() == 0) {
    return;
  }

  int start = 0;
  while (start < serialized.length() && chatHistoryCount < CHAT_HISTORY_MAX) {
    int end = serialized.indexOf('\n', start);
    if (end < 0) {
      end = serialized.length();
    }

    String line = serialized.substring(start, end);
    if (line.length() >= 3 && line[1] == '\t') {
      chatHistory[chatHistoryCount].fromUser = (line[0] == 'U');
      chatHistory[chatHistoryCount].text = decodeChatText(line.substring(2));
      chatHistoryCount++;
    }

    start = end + 1;
  }
}

void clearChatHistory() {
  chatLayoutDirty = true;
  chatHistoryCount = 0;
  chatScrollOffset = 0;

  preferences.begin(CHAT_PREF_NAMESPACE, false);
  preferences.remove(CHAT_PREF_KEY);
  preferences.end();

  USBSerial.println("Historial de chat eliminado");
  setStatusMessage("Historial eliminado", RGB565_GREEN);
}

int chatMaxCharsPerLine() {
  const int characterWidth = 6 * CHAT_TEXT_SIZE;
  const int maxBubbleWidth = (gfx->width() * 82) / 100;
  const int contentWidth = max(1, maxBubbleWidth - (CHAT_BUBBLE_TEXT_PADDING_X * 2));
  const int widthLimitedCharacters = max(1, contentWidth / characterWidth);
  return min(CHAT_BUBBLE_MAX_CHARS, widthLimitedCharacters);
}

int chatBubbleWidthForLines(const String lines[], int lineCount) {
  int longestLine = 0;
  for (int index = 0; index < lineCount; index++) {
    longestLine = max(longestLine, utf8VisibleLength(lines[index]));
  }

  const int contentWidth = longestLine * 6 * CHAT_TEXT_SIZE;
  const int maxBubbleWidth = (gfx->width() * 82) / 100;
  const int minBubbleWidth = min(150, maxBubbleWidth);
  const int paddedWidth = contentWidth + (CHAT_BUBBLE_TEXT_PADDING_X * 2);
  return constrain(paddedWidth, minBubbleWidth, maxBubbleWidth);
}

void fillChatBubbleClipped(
  int bubbleX,
  int bubbleY,
  int bubbleWidth,
  int bubbleBottom,
  int visibleTop,
  int visibleBottom,
  int cornerRadius,
  uint16_t color
) {
  if (bubbleY >= visibleTop && bubbleBottom <= visibleBottom) {
    gfx->fillRoundRect(bubbleX, bubbleY, bubbleWidth, bubbleBottom - bubbleY, cornerRadius, color);
  } else {
    gfx->fillRect(bubbleX, visibleTop, bubbleWidth, visibleBottom - visibleTop, color);
  }
}

namespace {
void prepareChatLayout() {
  if (!chatLayoutDirty) return;
  chatLayout.clear();
  chatLayout.resize(chatHistoryCount);
  chatContentHeight = 0;
  const int maxChars = chatMaxCharsPerLine();
  for (int i = 0; i < chatHistoryCount; ++i) {
    String lines[CHAT_SPLIT_MAX_LINES];
    const int count = splitTextIntoLines(chatHistory[i].text, lines, CHAT_SPLIT_MAX_LINES, maxChars);
    if (count == 0) continue;
    auto& bubble = chatLayout[i];
    bubble.width = chatBubbleWidthForLines(lines, count);
    bubble.height = count * CHAT_LINE_HEIGHT + CHAT_BUBBLE_PADDING_Y;
    bubble.lines.assign(lines, lines + count);
    chatContentHeight += (chatContentHeight ? 12 : 0) + bubble.height;
  }
  chatLayoutDirty = false;
}

bool moveChatPixels(int delta) {
  prepareChatLayout();
  const int visibleHeight = gfx->height() - CHAT_AREA_BOTTOM_MARGIN - CHAT_AREA_TOP;
  const int offset = constrain(chatScrollOffset + delta, 0, max(0, chatContentHeight - visibleHeight));
  if (offset == chatScrollOffset) return false;
  chatScrollOffset = offset;
  redrawChatViewport();
  return true;
}
}  // namespace

void scrollChatBy(int delta) {
  // The stock handler still handles touch wake and offers a step if no drag is tracked.
  if (watchPage == WatchPage::Chat && !navigationGestureTracking && !watchSosDemoVisible()) moveChatPixels(delta);
}

void drawStatusBar() {
  const bool recording = appState == STATE_RECORDING;
  const String status = statusText.isEmpty() ? uiText({"También puedes usar BOOT", "You can also press BOOT"})
                                            : singleLineStatus(localizeSystemMessage(statusText));
  drawPageText(fitText(status, 30), 25, 414, palette().ink, 1);
  auto action = chatTalk;
  if (recording) action.label = {"Terminar", "Stop recording"};
  else if (appState != STATE_IDLE) action.label = {"En curso", "Working"};
  drawDashboardButton(action, appState == STATE_IDLE || recording);
}

void drawReminderOverlay() {
  if (!reminderOverlay.visible || !gfx) return;
  gfx->fillScreen(palette().paper);
  gfx->fillRoundRect(20, 20, 370, 70, 22, palette().action);
  drawPageText(uiText({"Aviso sonando", "Reminder ringing"}), 46, 42, palette().onAction, 3);
  gfx->fillRoundRect(20, 102, 370, 292, 22, palette().surface);
  gfx->drawRoundRect(20, 102, 370, 292, 22, palette().outline);
  drawPageText(fitText(formatReminderScheduleText(reminderOverlay.scheduledAt), 28), 40, 124, palette().ink);
  String lines[9];
  const int count = splitTextIntoLines(reminderOverlay.text, lines, 9, 27);
  if (count == 0) drawPageText(uiText({"Alarma", "Alarm"}), 40, 164, palette().ink, 3);
  for (int i = 0; i < count; ++i) drawPageText(lines[i], 40, 164 + 24 * i, palette().ink);
  PageButton dismiss{20, 409, 370, 75, {"PWR  Cerrar aviso", "PWR  Dismiss"}, WatchPage::Home};
  drawDashboardButton(dismiss, true);
}

void updateIdleClockDisplay() {
  if (screenLocked || appState != STATE_IDLE ||
      (watchPage == WatchPage::Chat && statusText.length() > 0)) {
    return;
  }

  const time_t now = time(nullptr);
  if (now < 1700000000) {
    return;
  }

  struct tm timeInfo;
  localtime_r(&now, &timeInfo);
  if (timeInfo.tm_min == lastRenderedClockMinute) {
    return;
  }

  lastRenderedClockMinute = timeInfo.tm_min;
  renderChatScreen();
}

void drawChatMessages() {
  const int viewportTop = CHAT_AREA_TOP;
  const int viewportBottom = gfx->height() - CHAT_AREA_BOTTOM_MARGIN;
  prepareChatLayout();
  int cursorBottom = viewportBottom + chatScrollOffset;

  for (int index = chatHistoryCount - 1; index >= 0; index--) {
    const auto& bubble = chatLayout[index];
    if (bubble.lines.empty()) continue;
    const int bubbleWidth = bubble.width;
    const bool fromUser = chatHistory[index].fromUser;
    const int bubbleX = fromUser
      ? gfx->width() - CHAT_BUBBLE_SIDE_MARGIN - bubbleWidth
      : CHAT_BUBBLE_SIDE_MARGIN;
    const int bubbleY = cursorBottom - bubble.height;
    const int bubbleBottom = cursorBottom;

    if (bubbleBottom <= viewportTop) {
      break;
    }

    if (bubbleY >= viewportBottom) {
      cursorBottom = bubbleY - 12;
      continue;
    }

    const int visibleTop = max(bubbleY, viewportTop);
    const int visibleBottom = min(bubbleBottom, viewportBottom);

    const uint16_t bubbleColor = fromUser ? uiColorUserBubble() : uiColorReplyBubble();
    // A 2 px radius avoids the visibly stepped rings that large rounded
    // rectangles produce on this display, while keeping the bubble softened.
    const int cornerRadius = 2;

    fillChatBubbleClipped(
      bubbleX,
      bubbleY,
      bubbleWidth,
      bubbleBottom,
      visibleTop,
      visibleBottom,
      cornerRadius,
      bubbleColor
    );
    useChatTextStyle(fromUser ? palette().onAction : palette().ink, bubbleColor);

    for (unsigned lineIndex = 0; lineIndex < bubble.lines.size(); lineIndex++) {
      const int textX = bubbleX + CHAT_BUBBLE_TEXT_PADDING_X;
      const int textY = bubbleY + 20 + (lineIndex * CHAT_LINE_HEIGHT);
      const int textBottom = textY + (8 * CHAT_TEXT_SIZE);
      const bool buffered = gfx == scrollCanvas();
      if (buffered ? textBottom > viewportTop && textY < viewportBottom :
                     textY >= viewportTop && textBottom <= viewportBottom) {
        gfx->setCursor(textX, textY);
        printUiText(bubble.lines[lineIndex]);
      }
    }

    cursorBottom = bubbleY - 12;
  }
}

namespace {
void redrawChatViewport() {
  auto *canvas = scrollCanvas();
  Arduino_GFX *const display = gfx;
  if (canvas) gfx = canvas;
  drawChatBackdrop();
  drawChatMessages();
  if (canvas) {
    gfx = display;
    const int width = display->width();
    const int height = display->height() - CHAT_AREA_TOP - CHAT_AREA_BOTTOM_MARGIN;
    display->draw16bitRGBBitmap(0, CHAT_AREA_TOP, canvas->getFramebuffer() + width * CHAT_AREA_TOP, width, height);
  }
}

void drawPageText(const String& text, int x, int y, uint16_t color, int size) {
  useDefaultTextStyle();
  gfx->setTextSize(size);
  gfx->setTextColor(color);
  uiNativeTextSize = size;
  uiNativeTextColor = color;
  gfx->setCursor(x, y);
  printUiText(text);
}

String fitText(const String& text, int limit) {
  if (utf8VisibleLength(text) <= limit) return text;
  return text.substring(0, utf8SafePrefixLength(text, limit - 3)) + "...";
}

void drawIcon(Icon icon, int x, int y, uint16_t color) {
  constexpr uint16_t glyphs[][12] = {
    {0x060,0x0f0,0x198,0x108,0x108,0x108,0x108,0x30c,0x7fe,0x000,0x0f0,0x060}, // Bell
    {0x0f0,0x198,0x108,0x108,0x108,0x599,0x4f2,0x204,0x1f8,0x060,0x060,0x1f8}, // Microphone
    {0x000,0x004,0x604,0x62c,0x62c,0x62c,0x6ec,0x6ec,0x6ec,0x6ec,0x000,0x7fe}, // Statistics
    {0x7be,0x422,0x422,0x422,0x7be,0x000,0x000,0x7be,0x422,0x422,0x422,0x7be}, // Menu
    {0x7fe,0x442,0x442,0x7fe,0x482,0x482,0x482,0x482,0x482,0x482,0x482,0x7fe}, // Package
    {0x3fc,0x204,0x204,0x108,0x090,0x060,0x060,0x090,0x108,0x204,0x204,0x3fc}, // Hourglass
    {0x000,0x006,0x00c,0x018,0x030,0x060,0x4c0,0x780,0x300,0x000,0x000,0x000}, // Check
    {0x0f0,0x198,0x3fc,0x204,0x2f4,0x204,0x2f4,0x204,0x2f4,0x204,0x204,0x3fc}, // Report
    {0x000,0x060,0x7fe,0x060,0x000,0x018,0x7fe,0x018,0x000,0x180,0x7fe,0x180}, // Settings
    {0x0f0,0x30c,0x402,0x462,0x462,0x462,0x47a,0x402,0x402,0x30c,0x0f0,0x000}, // Clock
    {0x0f0,0x36c,0x492,0x492,0x7fe,0x492,0x492,0x7fe,0x492,0x492,0x36c,0x0f0}, // Language
  };
  if (icon == Icon::None) return;
  const auto& rows = glyphs[static_cast<unsigned>(icon) - 1];
  for (int row = 0; row < 12; ++row) {
    for (int col = 0; col < 12; ++col) {
      if (rows[row] & (0x800 >> col)) gfx->fillRect(x + 2 * col, y + 2 * row, 2, 2, color);
    }
  }
}

void drawButtonBackground(const PageButton& button, bool accent) {
  gfx->fillRoundRect(button.x, button.y, button.width, button.height, 22,
                      accent ? palette().action : palette().surface);
  if (!accent) {
    gfx->drawRoundRect(button.x, button.y, button.width, button.height, 22, palette().outline);
    gfx->drawRoundRect(button.x + 1, button.y + 1, button.width - 2, button.height - 2, 21, palette().outline);
  }
}

void drawDashboardButton(const PageButton& button, bool accent) {
  drawButtonBackground(button, accent);
  const char *label = uiText(button.label);
  const int chars = utf8VisibleLength(label);
  const int size = chars * 18 <= button.width - 16 && button.width >= 179 ? 3 : 2;
  drawPageText(label, button.x + (button.width - chars * 6 * size) / 2,
               button.y + (button.height - 8 * size) / 2, accent ? palette().onAction : palette().ink, size);
}

void drawTile(const PageButton& button, bool accent, int value) {
  drawButtonBackground(button, accent);
  const char *label = uiText(button.label);
  const int chars = utf8VisibleLength(label);
  const int center = button.y + button.height / 2;
  const uint16_t ink = accent ? palette().onAction : palette().ink;
  if (button.width < 190) {
    drawIcon(button.icon, button.x + (button.width - 24) / 2, center - 29, ink);
    drawPageText(label, button.x + (button.width - 12 * chars) / 2,
                 center + 9, ink);
    return;
  }
  gfx->fillRoundRect(button.x + 17, center - 25, 50, 50, 14, accent ? palette().onAction : palette().inset);
  drawIcon(button.icon, button.x + 30, center - 12, accent ? palette().action : ink);
  if (accent) {
    drawPageText(label, button.x + 88, center - 31, ink, 5);
    drawPageText(uiText(chatText), button.x + 88, center + 19, ink);
  } else if (value != -2 && button.destination != WatchPage::Orders) {
    drawPageText(uiText(incidentsText), button.x + 82, center - 22, ink);
    drawPageText(label, button.x + 82, center + 1, ink);
  } else {
    const int size = chars <= 13 ? 3 : 2;
    drawPageText(label, button.x + 82, center - 4 * size, ink, size);
  }
  if (value == -2) {
    drawPageText(">", button.x + button.width - 31, center - 8, ink);
  } else {
    char count[12] = "--";
    if (value >= 0) snprintf(count, sizeof(count), "%d", value);
    drawPageText(count, button.x + button.width - 17 - 12 * strlen(count), center - 8, ink);
  }
}

void drawDashboardStatus() {
  // The header is outside the chat scroll viewport.
  if (!panelHelp.isEmpty() || (watchPage != WatchPage::Home && watchPage != WatchPage::Chat)) return;
  const int y = watchPage == WatchPage::Home ? 62 : 38;
  gfx->fillRect(283, y, 106, 14, palette().paper);
  char label[22];
  const char *network = WiFi.status() == WL_CONNECTED ? "Wi-Fi" : uiText({"Sin red", "Offline"});
  if (batteryPercent < 0) snprintf(label, sizeof(label), "%s  --%%", network);
  else snprintf(label, sizeof(label), "%s  %d%%%s", network, batteryPercent, batteryCharging ? "+" : "");
  drawPageText(label, 289, y + 1, palette().muted, 1);
  if (watchPage == WatchPage::Home && watchSosStatus().enabled)
    drawPageText(uiText({"SOS de prueba activo", "SOS listening"}), 23, 69, palette().ink, 1);
}

bool isAlertPage() {
  return watchPage == WatchPage::Upcoming || watchPage == WatchPage::AlertHistory;
}

String dashboardItemTitle(const DashboardItem& item) {
  if (watchPage == WatchPage::Orders) return localizePrefix(item.title, {"Pedido ", "Order "});
  if (watchPage == WatchPage::Home || isAlertPage()) {
    if (item.title == "Recordatorio") return uiText({"Recordatorio", "Reminder"});
    if (item.title == "Alarma") return uiText({"Alarma", "Alarm"});
    return item.title;
  }
  return localizePrefix(item.title, {"Parte ", "Report "});
}

String dashboardItemStatus(const String& status) {
  constexpr UiLabel statuses[] = {
    {"Pendiente", "Pending"}, {"Resuelta", "Resolved"}, {"Enviado", "Sent"},
    {"Mostrado", "Shown"}, {"Cerrado", "Closed"}, {"Cancelado", "Cancelled"},
  };
  if (uiLanguage == UiLanguage::English) {
    for (const auto& label : statuses)
      if (status == label.spanish) return label.english;
  }
  return status;
}

String dashboardItemDetail(const DashboardItem& item) {
  if (watchPage == WatchPage::Orders) return localizePrefix(item.detail, {"Granja ", "Farm "});
  // A resolved incident's last line is a timestamp appended by the dashboard.
  if (uiLanguage == UiLanguage::English && !isAlertPage() && item.status == "Resuelta") {
    const int footer = item.detail.lastIndexOf('\n') + 1;
    if (footer > 0 && item.detail.indexOf("Cierre: ", footer) == footer)
      return item.detail.substring(0, footer) + localizePrefix(item.detail.substring(footer), {"Cierre: ", "Closed: "});
  }
  return item.detail;
}

void drawUpcoming(const DashboardSnapshot& data) {
  drawButtonBackground(homeUpcoming, false);
  drawIcon(Icon::Bell, 40, 108, palette().ink);
  drawPageText(uiText(upcomingText), 81, 111, palette().ink, 3);
  drawPageText(">", 357, 113, palette().ink);
  if (!data.count) {
    drawPageText(uiText(data.status == DashboardStatus::Ready ? UiLabel{"No hay avisos próximos", "No upcoming alerts"}
                                                             : notSyncedText),
                 41, 162, palette().muted);
    return;
  }
  for (uint8_t i = 0; i < data.count; ++i) {
    const auto& item = data.items[i];
    const String date = item.date.length() >= 16 ? item.date.substring(0, 5) + " " + item.date.substring(11) : item.date;
    const String description = singleLineStatus(item.detail.isEmpty() ? dashboardItemTitle(item) : item.detail);
    drawPageText(fitText(date + "  " + description, 27), 42, 151 + i * 24, palette().ink);
  }
}

const char *listTitle() {
  switch (watchPage) {
    case WatchPage::Upcoming: return uiText(upcomingText);
    case WatchPage::AlertHistory: return uiText({"Historial de avisos", "Alert history"});
    case WatchPage::Incidents: return uiText({"Todas las incidencias", "All incidents"});
    case WatchPage::Pending: return uiText({"Incidencias pendientes", "Pending incidents"});
    case WatchPage::Resolved: return uiText({"Incidencias resueltas", "Resolved incidents"});
    case WatchPage::Orders: return uiText(ordersText);
    default: return "";
  }
}

const char *syncSection() {
  // These are spoken commands interpreted by the challenge's Brain and backend.
  switch (watchPage) {
    case WatchPage::Upcoming: return "avisos próximos";
    case WatchPage::AlertHistory: return "historial de avisos";
    case WatchPage::Reminders: return "avisos";
    case WatchPage::IncidentMenu:
    case WatchPage::Incidents: return "incidencias";
    case WatchPage::Pending: return "incidencias pendientes";
    case WatchPage::Resolved: return "incidencias resueltas";
    case WatchPage::Orders: return "pedidos";
    default: return "el panel";
  }
}

void showPanelHelp(const String& command) {
  panelHelp = command;
  renderDashboard();
}

void showSyncHelp(const DashboardSnapshot& data) {
  String command = String("Actualiza ") + syncSection();
  if (data.status == DashboardStatus::MissingPage) {
    command += String(" desde el ") + (data.index + 1);
  }
  showPanelHelp(command);
}

void drawPanelHelp() {
  gfx->fillRoundRect(20, 95, 370, 318, 22, palette().surface);
  drawPageText(uiText({"Consulta por voz", "Voice commands"}), 39, 125, palette().ink, 3);
  drawPageText(uiText({"Pulsa BOOT para hablar", "Press BOOT. Say in Spanish:"}), 39, 180, palette().muted);
  drawPageText("1  Quiero anotar", 39, 224, palette().ink);
  drawPageText("   un recordatorio", 39, 251, palette().ink);
  String lines[3];
  const int count = splitTextIntoLines("2  " + panelHelp, lines, 3, 27);
  for (int i = 0; i < count; ++i) drawPageText(lines[i], 39, 296 + i * 24, palette().ink);
  drawDashboardButton(closeHelp, true);
}

constexpr int maxDetailLines = 28;
String preparedDetail;
String detailLines[maxDetailLines];

const char *partLabel(int part) {
  if (watchPage == WatchPage::Orders)
    return part == 0 ? uiText({"Entrega", "Delivery"}) : uiText({"Líneas de pedido", "Order items"});
  if (part != 0) return uiText({"Descripción", "Description"});
  return isAlertPage() ? uiText({"Horario", "Schedule"}) : uiText({"Resumen", "Summary"});
}

void prepareDetail(const DashboardItem& item, int part) {
  const String detail = dashboardItemDetail(item);
  String body;
  if (part <= 0) {
    body = dashboardItemTitle(item);
    body += '\n';
    body += watchPage == WatchPage::Orders ? localizePrefix(item.date, {"Entrega ", "Delivery "}) : item.date;
    body += '\n';
    body += dashboardItemStatus(item.status);
    if (part < 0 || watchPage == WatchPage::Orders) {
      body += "\n\n";
      if (part < 0) body += detail;
      else body += detail.substring(0, detail.indexOf('\n'));
    }
  } else {
    body = watchPage == WatchPage::Orders ? detail.substring(detail.indexOf('\n') + 1) : detail;
  }
  body = sanitizeDisplayText(body, true);
  if (body == preparedDetail) return;
  preparedDetail = body;
  detailLineCount = splitTextIntoLines(body, detailLines, maxDetailLines, 27);
}

int maxDetailOffset() {
  return max(0, detailLineCount * detailLineHeight - (detailContentBottom - detailContentTop));
}

void drawDetailText(const DashboardItem& item, int part, int offset, bool buffered) {
  prepareDetail(item, part);
  offset = constrain(offset, 0, maxDetailOffset());
  const int first = offset / detailLineHeight;
  for (int i = first; i < detailLineCount; ++i) {
    const int y = detailContentTop + i * detailLineHeight - offset;
    if (y >= detailContentBottom) break;
    if (buffered || (y >= detailContentTop && y + 16 <= detailContentBottom))
      drawPageText(detailLines[i], 40, y, palette().ink);
  }
}

void drawCarouselCard(const DashboardSnapshot& data, int part, int offset) {
  gfx->fillRoundRect(20, slideTop, 370, slideHeight, 22, palette().surface);
  gfx->drawRoundRect(20, slideTop, 370, slideHeight, 22, palette().outline);
  if (data.count) {
    const auto& item = data.items[0];
    drawPageText(part >= 0 ? partLabel(part) : uiText({"Vista del registro", "Record overview"}),
                 40, 115, palette().ink, 3);
    drawDetailText(item, part, offset, false);
  } else {
    const char *message = data.status == DashboardStatus::MissingPage ? uiText({"Por descargar", "Not downloaded"}) :
                          data.status == DashboardStatus::Unsynced ? uiText(notSyncedText) :
                          uiText({"No hay registros", "No records"});
    drawPageText(message, 40, 175, palette().ink, 3);
    if (data.status != DashboardStatus::Ready)
      drawPageText(uiText({"Actualiza para cargar", "Refresh to load records"}), 40, 220, palette().muted);
  }
}

bool moveDetailPixels(int delta) {
  const auto data = watchDashboard();
  if (!data.count) return false;
  prepareDetail(data.items[0], cardPart);
  const int offset = constrain(detailOffset + delta, 0, maxDetailOffset());
  if (offset == detailOffset) return false;
  detailOffset = offset;
  auto *canvas = scrollCanvas();
  if (canvas) {
    auto *display = gfx;
    gfx = canvas;
    gfx->fillRect(0, detailContentTop - 22, gfx->width(), detailContentBottom - detailContentTop + 44, palette().paper);
    gfx->fillRoundRect(20, slideTop, 370, slideHeight, 22, palette().surface);
    gfx->drawRoundRect(20, slideTop, 370, slideHeight, 22, palette().outline);
    drawDetailText(data.items[0], cardPart, offset, true);
    gfx = display;
    gfx->draw16bitRGBBitmap(0, detailContentTop, canvas->getFramebuffer() + gfx->width() * detailContentTop,
                           gfx->width(), detailContentBottom - detailContentTop);
  } else {
    gfx->fillRect(40, detailContentTop, 327, detailContentBottom - detailContentTop, palette().surface);
    drawDetailText(data.items[0], cardPart, offset, false);
  }
  return true;
}

bool canMove(const DashboardSnapshot& data, int direction) {
  if (cardPart >= 0) return data.count && (direction < 0 ? cardPart == 1 : cardPart == 0);
  return data.total && (direction < 0 ? data.index > 0 : data.index + 1 < data.total);
}

void finishCarouselMove(unsigned index, int part) {
  detailOffset = 0;
  cardPart = part;
  watchIndex = index;
  selectWatchDashboard(dashboardView(watchPage), index);
  renderDashboard();
}

struct CarouselSlide {
  uint16_t *previous = nullptr;
  uint16_t *next = nullptr;
  uint16_t *frame = nullptr;
  int direction = 0;
  unsigned index = 0;
  int part = -1;
  int top = slideTop;
  int height = slideHeight;
  int distance = 0;
  int animationStart = 0;
  int animationEnd = 0;
  uint32_t started = 0;
  uint32_t lastFrame = 0;
  bool settling = false;
};

CarouselSlide slide;

bool prepareSlideBuffers(int direction, int top, int height) {
  if (!scrollCanvas()) return false;
  const size_t bytes = gfx->width() * gfx->height() * sizeof(uint16_t);
  if (!slide.previous) slide.previous = static_cast<uint16_t *>(heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM));
  if (!slide.next) slide.next = static_cast<uint16_t *>(heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM));
  if (!slide.frame) slide.frame = static_cast<uint16_t *>(heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM));
  if (!slide.previous || !slide.next || !slide.frame) return false;
  slide.direction = direction;
  slide.top = top;
  slide.height = height;
  slide.distance = 0;
  slide.lastFrame = 0;
  return true;
}

void captureSlidePixels(uint16_t *output) {
  const int width = gfx->width();
  memcpy(output, scrollCanvas()->getFramebuffer() + width * slide.top, width * slide.height * sizeof(uint16_t));
}

bool prepareSlide(int direction) {
  const auto data = watchDashboard();
  if (!canMove(data, direction) || !prepareSlideBuffers(direction, slideTop, slideHeight)) return false;
  slide.index = cardPart >= 0 ? data.index : data.index + direction;
  slide.part = cardPart >= 0 ? cardPart + direction : -1;
  auto *display = gfx;
  gfx = scrollCanvas();
  gfx->fillRect(0, slideTop, gfx->width(), slideHeight, palette().paper);
  drawCarouselCard(data, cardPart, detailOffset);
  captureSlidePixels(slide.previous);
  gfx->fillRect(0, slideTop, gfx->width(), slideHeight, palette().paper);
  drawCarouselCard(watchDashboardAt(slide.index), slide.part, 0);
  captureSlidePixels(slide.next);
  gfx = display;
  return true;
}

void drawSlide(int distance) {
  const int width = gfx->width();
  distance = constrain(distance, 0, width);
  if (slide.distance == distance) return;
  slide.distance = distance;
  for (int row = 0; row < slide.height; ++row) {
    const auto *previous = slide.previous + row * width;
    const auto *next = slide.next + row * width;
    auto *destination = slide.frame + row * width;
    const int remain = width - distance;
    if (slide.direction > 0) {
      memcpy(destination, previous + distance, remain * sizeof(uint16_t));
      memcpy(destination + remain, next, distance * sizeof(uint16_t));
    } else {
      memcpy(destination, next + remain, distance * sizeof(uint16_t));
      memcpy(destination + distance, previous, remain * sizeof(uint16_t));
    }
  }
  gfx->draw16bitRGBBitmap(0, slide.top, slide.frame, width, slide.height);
}

void finishSlide(bool advance, uint32_t now) {
  slide.settling = true;
  slide.animationStart = slide.distance;
  slide.animationEnd = advance ? gfx->width() : 0;
  slide.started = now;
}

void serviceSlide(uint32_t now) {
  constexpr int duration = 175;
  const uint32_t elapsed = now - slide.started;
  if (!slide.settling || now - slide.lastFrame < 29) return;
  slide.lastFrame = now;
  if (elapsed >= duration) {
    const bool advanceRecord = slide.animationEnd > 0 && slide.top != 0;
    slide.settling = false;
    slide.direction = 0;
    if (advanceRecord) finishCarouselMove(slide.index, slide.part);
    else renderChatScreen();
    return;
  }
  const int remaining = duration - elapsed;
  const int offset = slide.animationEnd + (slide.animationStart - slide.animationEnd) * remaining * remaining /
                                          (duration * duration);
  drawSlide(offset);
}

void moveCarousel(int direction) {
  const auto data = watchDashboard();
  if (!canMove(data, direction)) return;
  if (prepareSlide(direction)) finishSlide(true, millis());
  else finishCarouselMove(cardPart >= 0 ? data.index : data.index + direction, cardPart >= 0 ? cardPart + direction : -1);
}

void drawCarousel(const DashboardSnapshot& data) {
  drawCarouselCard(data, cardPart, detailOffset);
  if (data.total > 0) {
    drawDashboardButton(previousItem, canMove(data, -1));
    drawDashboardButton(nextItem, canMove(data, 1));
    char position[28];
    if (cardPart >= 0) snprintf(position, sizeof(position), "%d / 2", cardPart + 1);
    else snprintf(position, sizeof(position), "%u / %u%s", data.index + 1, data.total, data.limited ? "+" : "");
    drawPageText(position, (410 - 12 * strlen(position)) / 2, 388, palette().muted);
  }
  if (data.count && cardPart < 0) {
    drawDashboardButton(openCard, true);
    drawDashboardButton(listSync);
  } else if (data.count && cardPart == 1 && isAlertPage() && !data.items[0].detail.isEmpty()) {
    drawDashboardButton(alertSpeech, true);
  } else {
    drawDashboardButton(panelSync, true);
  }
}

const PageButton *menuButtons(unsigned& count) {
  count = 3;
  switch (watchPage) {
    case WatchPage::Statistics: return statButtons;
    case WatchPage::Menu: return moreButtons;
    case WatchPage::IncidentMenu: return incidentButtons;
    case WatchPage::Settings: return settingsButtons;
    case WatchPage::Reminders:
      count = 2;
      return reminderButtons;
    default:
      count = 0;
      return nullptr;
  }
}

const char *pageTitle() {
  switch (watchPage) {
    case WatchPage::Statistics: return uiText(statisticsText);
    case WatchPage::Menu: return uiText(moreText);
    case WatchPage::Reminders: return uiText(remindersText);
    case WatchPage::IncidentMenu: return uiText(incidentsText);
    case WatchPage::Settings: return uiText(settingsText);
    case WatchPage::Theme: return uiText(themeText);
    case WatchPage::Language: return uiText(languageText);
    case WatchPage::Sos: return uiText(sosText);
    default:
      if (cardPart >= 0) {
        if (watchPage == WatchPage::Orders) return uiText({"Pedido", "Order"});
        return isAlertPage() ? uiText({"Aviso", "Alert"}) : uiText({"Incidencia", "Incident"});
      }
      return listTitle();
  }
}

PageButton paletteButton(unsigned index) {
  return {20, 93 + static_cast<int>(index) * 133, 370, 115, palettes[index].name, WatchPage::Theme};
}

void drawThemeSettings() {
  for (unsigned i = 0; i < paletteCount; ++i) {
    const auto button = paletteButton(i);
    drawButtonBackground(button, false);
    gfx->fillRoundRect(39, button.y + 35, 44, 44, 12, palettes[i].action);
    gfx->fillRoundRect(45, button.y + 41, 32, 32, 8, palettes[i].onAction);
    drawPageText(uiText(button.label), 100, button.y + (i == paletteIndex ? 29 : 45), palette().ink, 3);
    if (i == paletteIndex) {
      drawIcon(Icon::Check, 103, button.y + 59, palette().ink);
      drawPageText(uiText({"En uso", "Active"}), 138, button.y + 63, palette().ink);
    }
  }
}

void drawLanguageSettings() {
  for (unsigned i = 0; i < sizeof(languageButtons) / sizeof(languageButtons[0]); ++i) {
    const auto& button = languageButtons[i];
    const bool selected = i == static_cast<unsigned>(uiLanguage);
    drawDashboardButton(button, selected);
    if (selected) drawIcon(Icon::Check, button.x + button.width - 48, button.y + (button.height - 24) / 2,
                           palette().onAction);
  }
  if (languageSaveError)
    drawPageText(uiText({"No se guardó el idioma", "Could not save language"}), 36, 427, palette().ink);
}

void drawSosSettings() {
  const auto& state = watchSosStatus();
  gfx->fillRoundRect(20, 96, 370, 236, 22, palette().surface);
  gfx->drawRoundRect(20, 96, 370, 236, 22, palette().outline);
  drawPageText(uiText({"Simulación local", "Local simulation"}), 40, 119, palette().ink, 3);
  drawPageText(watchSosPhrase(uiLanguage == UiLanguage::English), 40, 168, palette().ink, 3);
  drawPageText(uiText({"3 veces, dejando una pausa", "3 times with a short pause"}), 40, 211, palette().muted);
  const char *feedback = nullptr;
  switch (state.feedback) {
    case SosFeedback::RepeatPhrase: feedback = uiText({"Repite la misma frase", "Repeat the same phrase"}); break;
    case SosFeedback::TimeExpired: feedback = uiText({"Tiempo agotado", "Time is up"}); break;
    case SosFeedback::MicrophoneError: feedback = uiText({"Micrófono no disponible", "Microphone unavailable"}); break;
    case SosFeedback::StorageError: feedback = uiText({"Error al guardar la frase", "Could not save phrase"}); break;
    default: break;
  }
  char progress[28];
  if (state.learning) {
    snprintf(progress, sizeof(progress), "%s %u / 3", uiText({"Escuchando...", "Listening..."}),
             static_cast<unsigned>(state.samples));
    drawPageText(progress, 40, 255, palette().ink);
  } else {
    drawPageText(state.enabled ? uiText({"Escucha activa", "Listening enabled"}) :
                 state.trained ? uiText({"Escucha en pausa", "Listening paused"}) :
                 uiText({"Aprende la frase", "Teach the phrase"}),
                 40, 255, palette().ink);
  }
  if (feedback) drawPageText(feedback, 40, 287, palette().muted);
  if (state.learning || !state.trained) {
    auto button = sosToggle;
    button.label = state.learning ? UiLabel{"Cancelar", "Cancel"} : UiLabel{"Aprender y activar", "Learn and enable"};
    drawDashboardButton(button, true);
  } else {
    drawDashboardButton(sosLearn);
    auto button = sosToggle;
    if (state.enabled) button.label = {"Pausar escucha", "Pause listening"};
    drawDashboardButton(button, true);
  }
}

void drawSosDemo() {
  gfx->fillScreen(palette().paper);
  gfx->fillRoundRect(20, 20, 370, 81, 22, palette().action);
  drawPageText(uiText({"SOS SIMULADO", "SIMULATED SOS"}), 48, 48, palette().onAction, 4);
  gfx->fillRoundRect(20, 117, 370, 265, 22, palette().surface);
  gfx->drawRoundRect(20, 117, 370, 265, 22, palette().outline);
  drawIcon(Icon::Bell, 193, 145, palette().ink);
  drawPageText(uiText({"Llamada de prueba", "Test call"}), 42, 213, palette().ink, 3);
  drawPageText(uiText({"3 repeticiones detectadas", "3 repetitions detected"}), 42, 270, palette().muted);
  drawDashboardButton(sosClose, true);
}

void paintDashboard() {
  gfx->fillScreen(palette().paper);
  if (!panelHelp.isEmpty()) {
    drawDashboardButton(pageBack);
    drawPanelHelp();
    return;
  }
  const auto data = watchDashboard();
  if (watchPage == WatchPage::Home) {
    drawPageText(uiText({"Hoy en granja", "On the farm"}), 22, 30, palette().ink, 3);
    drawPageText(currentSpainTimeText(), 292, 31, palette().ink, 3);
    drawDashboardStatus();
    drawUpcoming(data);
    drawTile(homeChat, true);
    drawTile(homeStatistics, false);
    drawTile(homeMenu, false);
    return;
  }
  drawDashboardButton(pageBack);
  const String title = pageTitle();
  const int length = utf8VisibleLength(title);
  if (length > 20) {
    const int divider = title.lastIndexOf(' ');
    drawPageText(title.substring(0, divider), 147, 27, palette().ink);
    drawPageText(title.substring(divider + 1), 147, 49, palette().ink);
  } else {
    drawPageText(title, 147, 34, palette().ink, length <= 14 ? 3 : 2);
  }
  if (isCarousel(watchPage)) {
    drawCarousel(data);
  } else if (watchPage == WatchPage::Theme) {
    drawThemeSettings();
  } else if (watchPage == WatchPage::Language) {
    drawLanguageSettings();
  } else if (watchPage == WatchPage::Sos) {
    drawSosSettings();
  } else {
    unsigned buttonCount;
    const auto *buttons = menuButtons(buttonCount);
    const int stats[] = {data.orders, data.pending, data.resolved};
    for (unsigned i = 0; i < buttonCount; ++i)
      drawTile(buttons[i], false, watchPage == WatchPage::Statistics ? stats[i] : -2);
    if (watchPage == WatchPage::Statistics || watchPage == WatchPage::Reminders) drawDashboardButton(panelSync, true);
  }
}

void renderDashboard() {
  auto *canvas = scrollCanvas();
  auto *display = gfx;
  if (canvas) gfx = canvas;
  paintDashboard();
  if (canvas) {
    gfx = display;
    gfx->draw16bitRGBBitmap(0, 0, canvas->getFramebuffer(), gfx->width(), gfx->height());
  }
}

bool beginPageTransition(int direction) {
  if (watchPage == WatchPage::Chat || !prepareSlideBuffers(direction, 0, gfx->height())) return false;
  auto *display = gfx;
  gfx = scrollCanvas();
  paintDashboard();
  captureSlidePixels(slide.previous);
  gfx = display;
  return true;
}

void presentWatchPage() {
  if (slide.direction && slide.top == 0 && watchPage != WatchPage::Chat) {
    auto *display = gfx;
    gfx = scrollCanvas();
    paintDashboard();
    captureSlidePixels(slide.next);
    gfx = display;
    finishSlide(true, millis());
  } else {
    slide.direction = 0;
    renderChatScreen();
  }
}

void choosePalette(unsigned index) {
  if (index >= paletteCount || index == paletteIndex) return;
  paletteIndex = index;
  if (preferences.begin(uiPreferences, false)) {
    preferences.putUChar(themePreference, paletteIndex);
    preferences.end();
  }
  renderDashboard();
}

void chooseLanguage(UiLanguage language) {
  languageSaveError = false;
  if (language != uiLanguage) {
    languageSaveError = true;
    if (preferences.begin(uiPreferences, false)) {
      languageSaveError = preferences.putUChar(languagePreference, static_cast<uint8_t>(language)) != sizeof(uint8_t);
      preferences.end();
    }
    if (!languageSaveError) uiLanguage = language;
  }
  renderDashboard();
}

void selectDashboardTarget(int x, int y) {
  if (watchSosDemoVisible()) {
    if (sosClose.contains(x, y)) closeWatchSosDemo();
    return;
  }
  if (!panelHelp.isEmpty()) {
    if (closeHelp.contains(x, y) || pageBack.contains(x, y)) {
      panelHelp = "";
      renderDashboard();
    }
    return;
  }
  if (watchPage == WatchPage::Chat) {
    if (appState == STATE_IDLE && chatBack.contains(x, y)) returnToParent();
    else if (chatTalk.contains(x, y) && !recordButton.isPressed() && !powerButton.isPressed())
      handleButtonRelease(0);
    return;
  }
  if (watchPage != WatchPage::Home && pageBack.contains(x, y)) {
    returnToParent();
    return;
  }
  const auto data = watchDashboard();
  if (isCarousel(watchPage)) {
    if (previousItem.contains(x, y)) moveCarousel(-1);
    else if (nextItem.contains(x, y)) moveCarousel(1);
    else if (cardPart < 0 && data.count &&
             (openCard.contains(x, y) || (x >= 20 && x < 390 && y >= slideTop && y < slideTop + slideHeight))) {
      beginPageTransition(1);
      rememberWatchPage();
      setWatchPage(watchPage, data.index, 0);
      presentWatchPage();
    } else if (cardPart == 1 && isAlertPage() && data.count && !data.items[0].detail.isEmpty() && alertSpeech.contains(x, y)) {
      if (!queueAlertSpeech(data.items[0])) {
        const char *group = watchPage == WatchPage::Upcoming ? " de los próximos" : " del historial";
        showPanelHelp(String("Lee el aviso ") + (data.index + 1) + group);
      }
    } else if ((cardPart < 0 && data.count ? listSync : panelSync).contains(x, y)) {
      showSyncHelp(data);
    }
    return;
  }
  if (watchPage == WatchPage::Home) {
    const PageButton *buttons[] = {&homeUpcoming, &homeChat, &homeStatistics, &homeMenu};
    for (const auto *button : buttons) {
      if (button->contains(x, y)) {
        const unsigned row = (y >= 175 && data.count > 1) ? 1 : 0;
        const unsigned index = button == &homeUpcoming && data.count ? data.positions[row] : UINT_MAX;
        changePage(button->destination, index);
        return;
      }
    }
  } else if (watchPage == WatchPage::Theme) {
    for (unsigned i = 0; i < paletteCount; ++i)
      if (paletteButton(i).contains(x, y)) choosePalette(i);
  } else if (watchPage == WatchPage::Language) {
    for (unsigned i = 0; i < sizeof(languageButtons) / sizeof(languageButtons[0]); ++i)
      if (languageButtons[i].contains(x, y)) chooseLanguage(static_cast<UiLanguage>(i));
  } else if (watchPage == WatchPage::Sos) {
    const auto& state = watchSosStatus();
    if (sosToggle.contains(x, y)) {
      if (!state.trained || state.learning) trainWatchSos(uiLanguage == UiLanguage::English);
      else toggleWatchSos();
    } else if (sosLearn.contains(x, y) && state.trained && !state.learning) {
      trainWatchSos(uiLanguage == UiLanguage::English);
    }
  } else {
    unsigned count;
    const auto *buttons = menuButtons(count);
    for (unsigned i = 0; i < count; ++i) {
      if (buttons[i].contains(x, y)) {
        changePage(buttons[i].destination);
        return;
      }
    }
    if ((watchPage == WatchPage::Statistics || watchPage == WatchPage::Reminders) && panelSync.contains(x, y))
      showSyncHelp(data);
  }
}

bool moveVertical(int pixels) {
  if (watchPage == WatchPage::Chat) return moveChatPixels(pixels);
  return isCarousel(watchPage) && moveDetailPixels(-pixels);
}
}  // namespace

void handleWatchNavigation() {
  enum class Axis : uint8_t { Undecided, Vertical, Horizontal, Ignored };
  static Axis axis = Axis::Undecided;
  static uint32_t lastPoll = 0;
  static uint32_t lastMovement = 0;
  static int velocity = 0;
  static bool waitForRelease = false;
  static TouchPoint first{};
  static TouchPoint last{};
  const uint32_t now = millis();
  const bool canStopRecording = appState == STATE_RECORDING && watchPage == WatchPage::Chat;
  const bool available = uiMode == UI_MODE_CHAT && !screenLocked && !reminderOverlay.visible &&
                         (appState == STATE_IDLE || canStopRecording);
  if (!available) {
    velocity = 0;
    slide.direction = 0;
    slide.settling = false;
    if (navigationGestureTracking || screenLocked) waitForRelease = true;
    navigationGestureTracking = false;
    return;
  }
  if (slide.settling) {
    serviceSlide(now);
    return;
  }
  if (now - lastPoll < TOUCH_POLL_MS) return;
  lastPoll = now;
  TouchPoint point;
  if (!readTouchPoint(point)) return;
  if (waitForRelease) {
    waitForRelease = point.touched;
    return;
  }
  if (point.touched) {
    markUserInteraction();
    if (!navigationGestureTracking) {
      first = last = point;
      velocity = 0;
      axis = Axis::Undecided;
      navigationGestureTracking = true;
      return;
    }
    const int dx = point.x - first.x;
    const int dy = point.y - first.y;
    if (axis == Axis::Undecided && max(abs(dx), abs(dy)) >= 9) {
      if (watchSosDemoVisible()) {
        axis = Axis::Ignored;
      } else if (abs(dy) >= abs(dx) && !canStopRecording && panelHelp.isEmpty() && (watchPage == WatchPage::Chat || isCarousel(watchPage))) {
        axis = Axis::Vertical;
      } else if (abs(dx) > abs(dy) && panelHelp.isEmpty() && isCarousel(watchPage)) {
        axis = Axis::Horizontal;
        prepareSlide(dx < 0 ? 1 : -1);
      } else {
        axis = Axis::Ignored;
      }
    }
    if (axis == Axis::Vertical) {
      const int pixels = point.y - last.y;
      if (pixels && moveVertical(pixels)) {
        velocity = constrain((velocity + pixels) / 2, -36, 36);
        lastMovement = now;
      } else {
        velocity /= 2;
      }
    } else if (axis == Axis::Horizontal && slide.direction) {
      drawSlide(constrain(-dx * slide.direction, 0, gfx->width()));
    }
    last = point;
    return;
  }
  if (navigationGestureTracking) {
    navigationGestureTracking = false;
    if (axis == Axis::Horizontal) {
      const int dx = last.x - first.x;
      const bool advance = abs(dx) >= 58;
      if (slide.direction) finishSlide(advance && -dx * slide.direction > 0, now);
      else if (advance) moveCarousel(dx < 0 ? 1 : -1);
    } else if (axis != Axis::Vertical || now - lastMovement > 90) {
      velocity = 0;
    }
    if (axis == Axis::Undecided) selectDashboardTarget(last.x, last.y);
  } else if (velocity) {
    if (moveVertical(velocity)) velocity = velocity * 3 / 4;
    else velocity = 0;
  }
}

void renderChatScreen() {
  if (screenLocked || uiMode != UI_MODE_CHAT) {
    return;
  }
  if (reminderOverlay.visible) {
    drawReminderOverlay();
    return;
  }
  if (watchSosDemoVisible()) {
    slide.direction = 0;
    slide.settling = false;
    drawSosDemo();
    return;
  }
  if (appState != STATE_IDLE && watchPage != WatchPage::Chat) {
    slide.direction = 0;
    slide.settling = false;
    rememberWatchPage();
    setWatchPage(WatchPage::Chat, 0, -1);
  }
  if (watchPage != WatchPage::Chat) {
    if (slide.direction == 0) renderDashboard();
    return;
  }
  gfx->fillScreen(uiColorBackground());
  redrawChatViewport();
  if (!chatHistoryCount) {
    drawPageText(uiText({"Empieza a hablar", "Start speaking"}), 56, 203, palette().ink, 3);
    drawPageText(uiText({"Toca Hablar o pulsa BOOT", "Tap Speak or press BOOT"}), 56, 244, palette().muted);
  }
  drawDashboardButton(chatBack);
  drawPageText(uiText(chatText), 148, 26, palette().ink);
  drawDashboardStatus();
  drawStatusBar();
}

void setStatusMessage(const String& text, uint16_t color) {
  statusText = sanitizeDisplayText(text, false);
  statusColor = color;
  if (uiMode == UI_MODE_CHAT) {
    renderChatScreen();
  }
}

void showIdlePrompt() {
  statusText = "";
  statusColor = RGB565_CYAN;
  lastRenderedClockMinute = -1;
  renderChatScreen();
  return;
}

String maskedPassword(const String& value) {
  String masked = "";
  masked.reserve(value.length());
  for (size_t i = 0; i < value.length(); i++) {
    masked += '*';
  }
  return masked;
}

void loadWiFiCredentials() {
  const String firmwareSignature = ESP.getSketchMD5();

  preferences.begin(WIFI_PREF_NAMESPACE, false);
  const String savedFirmwareSignature = preferences.getString(WIFI_PREF_FIRMWARE_KEY, "");
  if (firmwareSignature.length() > 0 && firmwareSignature != savedFirmwareSignature) {
    // A newly uploaded sketch must use the Wi-Fi values compiled into it.
    preferences.putString(WIFI_PREF_SSID_KEY, DEFAULT_WIFI_SSID);
    preferences.putString(WIFI_PREF_PASS_KEY, DEFAULT_WIFI_PASS);
    preferences.putString(WIFI_PREF_FIRMWARE_KEY, firmwareSignature);
    USBSerial.println("Firmware nuevo: WiFi actualizada desde el sketch");
  }

  configuredWifiSsid = preferences.getString(WIFI_PREF_SSID_KEY, "");
  configuredWifiPass = preferences.getString(WIFI_PREF_PASS_KEY, "");
  preferences.end();

  configuredWifiSsid.trim();

  if (configuredWifiSsid.length() == 0) {
    configuredWifiSsid = DEFAULT_WIFI_SSID;
    configuredWifiPass = DEFAULT_WIFI_PASS;
  }
}

void saveWiFiCredentials(const String& ssid, const String& password) {
  configuredWifiSsid = ssid;
  configuredWifiPass = password;
  preferences.begin(WIFI_PREF_NAMESPACE, false);
  preferences.putString(WIFI_PREF_SSID_KEY, configuredWifiSsid);
  preferences.putString(WIFI_PREF_PASS_KEY, configuredWifiPass);
  preferences.end();
}

void scanWiFiNetworks() {
  wifiNetworkCount = 0;
  WiFi.mode(WIFI_STA);
  WiFi.disconnect(false, false);
  delay(60);

  wifiStatusMessage = "Escaneando WiFi...";
  const int found = WiFi.scanNetworks(false, true);
  USBSerial.print("WiFi scan found: ");
  USBSerial.println(found);

  for (int i = 0; i < found && wifiNetworkCount < WIFI_SCAN_MAX_RESULTS; i++) {
    const String ssid = WiFi.SSID(i);
    if (ssid.length() == 0) {
      continue;
    }

    bool duplicate = false;
    for (int j = 0; j < wifiNetworkCount; j++) {
      if (wifiNetworkSsids[j] == ssid) {
        duplicate = true;
        break;
      }
    }
    if (duplicate) {
      continue;
    }

    wifiNetworkSsids[wifiNetworkCount] = ssid;
    wifiNetworkRssi[wifiNetworkCount] = WiFi.RSSI(i);
    wifiNetworkCount++;
  }
  WiFi.scanDelete();

  wifiSelectedNetworkIndex = -1;
  for (int i = 0; i < wifiNetworkCount; i++) {
    if (wifiNetworkSsids[i] == configuredWifiSsid) {
      wifiSelectedNetworkIndex = i;
      break;
    }
  }
  wifiStatusMessage = (wifiNetworkCount > 0) ? "Toca una red" : "Sin redes";
}

namespace {
void drawWiFiHeader(const char *title) {
  gfx->fillScreen(uiColorBackground());
  drawBatteryIndicator();
  String label = "Wi-Fi  ";
  label += DEVICE_ID;
  drawPageText(label, 12, 34, palette().ink);
  drawPageText(title, 14, 64, palette().ink, 3);
}
}  // namespace

void renderWiFiSelectionScreen() {
  drawWiFiHeader(uiText({"Selecciona WiFi", "Choose Wi-Fi"}));

  for (int i = 0; i < wifiNetworkCount; i++) {
    const int y = WIFI_LIST_TOP + (i * WIFI_LIST_ROW_HEIGHT);
    const bool selected = (i == wifiSelectedNetworkIndex);
    const uint16_t fill = selected ? uiColorReplyBubble() : uiColorPanel();
    gfx->fillRoundRect(12, y, gfx->width() - 24, WIFI_LIST_ROW_HEIGHT - 4, 8, fill);
    gfx->drawRoundRect(12, y, gfx->width() - 24, WIFI_LIST_ROW_HEIGHT - 4, 8, palette().outline);
    drawPageText(fitText(wifiNetworkSsids[i], 20), 22, y + 22, palette().ink);
    gfx->setCursor(gfx->width() - 82, y + 22);
    gfx->print(String(wifiNetworkRssi[i]));
    gfx->print(" dBm");
  }

  const int barY = gfx->height() - WIFI_ACTION_BAR_HEIGHT;
  gfx->fillRect(0, barY, gfx->width(), WIFI_ACTION_BAR_HEIGHT, uiColorHeader());
  gfx->drawFastHLine(0, barY, gfx->width(), uiColorPanel());

  const int buttonWidth = (gfx->width() - 30) / 2;
  gfx->fillRoundRect(10, barY + 8, buttonWidth, 36, 8, uiColorPanel());
  gfx->drawRoundRect(10, barY + 8, buttonWidth, 36, 8, palette().outline);
  gfx->fillRoundRect(20 + buttonWidth, barY + 8, buttonWidth, 36, 8, uiColorPanel());
  gfx->drawRoundRect(20 + buttonWidth, barY + 8, buttonWidth, 36, 8, palette().outline);
  drawPageText(uiText({"Reescanear", "Scan again"}), 26, barY + 22, palette().ink);
  drawPageText(configuredWifiSsid.isEmpty() ? uiText({"Sin guardada", "None saved"}) : uiText({"Usar guardada", "Use saved"}),
               30 + buttonWidth, barY + 22, palette().ink);
  drawPageText(fitText(localizeSystemMessage(wifiStatusMessage), 28), 14, barY - 18, palette().muted);
}

String wifiKeyboardRowText(int rowIndex) {
  if (wifiKeyboardSymbols) {
    switch (rowIndex) {
      case 0: return "1234567890";
      case 1: return "!@#$%^&*()";
      case 2: return "-_=+[]{}\\";
      default: return "/?.,:;<>|";
    }
  }

  switch (rowIndex) {
    case 0: return "1234567890";
    case 1: return wifiKeyboardUppercase ? "QWERTYUIOP" : "qwertyuiop";
    case 2: return wifiKeyboardUppercase ? "ASDFGHJKL" : "asdfghjkl";
    default: return wifiKeyboardUppercase ? "ZXCVBNM.-_" : "zxcvbnm.-_";
  }
}

void renderWiFiPasswordScreen() {
  drawWiFiHeader(uiText({"Clave WiFi", "Wi-Fi password"}));
  const bool selected = wifiSelectedNetworkIndex >= 0 && wifiSelectedNetworkIndex < wifiNetworkCount;
  drawPageText("SSID:", 14, 96, palette().ink);
  drawPageText(fitText(selected ? wifiNetworkSsids[wifiSelectedNetworkIndex] : configuredWifiSsid, 24), 87, 96, palette().ink);

  gfx->fillRoundRect(12, 112, gfx->width() - 24, 44, 8, uiColorPanel());
  gfx->drawRoundRect(12, 112, gfx->width() - 24, 44, 8, palette().outline);
  drawPageText(maskedPassword(wifiPasswordInput), 20, 129, palette().ink);
  drawPageText(fitText(localizeSystemMessage(wifiStatusMessage), 28), 14, 165, palette().muted);

  const int keyboardWidth = gfx->width() - 24;
  for (int row = 0; row < 4; row++) {
    const String rowText = wifiKeyboardRowText(row);
    const int count = rowText.length();
    const int keyWidth = (keyboardWidth - ((count - 1) * WIFI_KEY_GAP)) / count;
    const int y = WIFI_KEYBOARD_TOP + (row * (WIFI_KEY_HEIGHT + WIFI_KEY_GAP));
    for (int col = 0; col < count; col++) {
      const int x = 12 + (col * (keyWidth + WIFI_KEY_GAP));
      gfx->fillRoundRect(x, y, keyWidth, WIFI_KEY_HEIGHT, 6, uiColorPanel());
      gfx->drawRoundRect(x, y, keyWidth, WIFI_KEY_HEIGHT, 6, palette().ink);
      useDefaultTextStyle();
      gfx->setTextSize(2);
      gfx->setTextColor(palette().ink, uiColorPanel());
      gfx->setCursor(x + (keyWidth / 2) - 6, y + 28);
      gfx->print(rowText[col]);
    }
  }

  const int actionY = WIFI_KEYBOARD_TOP + (4 * (WIFI_KEY_HEIGHT + WIFI_KEY_GAP)) + 4;
  const int actionCount = 6;
  const char *labels[actionCount] = {
    uiText({"Redes", "List"}), uiText({"Mayús", "Shift"}), wifiKeyboardSymbols ? "ABC" : uiText({"Sím", "Sym"}),
    uiText({"Esp", "Space"}), "<-", "OK",
  };
  const uint16_t colors[actionCount] = {palette().ink, palette().ink, palette().ink, palette().ink, RGB565_RED, palette().ink};
  const int actionWidth = (gfx->width() - 24 - ((actionCount - 1) * WIFI_KEY_GAP)) / actionCount;
  for (int i = 0; i < actionCount; i++) {
    const int x = 12 + (i * (actionWidth + WIFI_KEY_GAP));
    gfx->fillRoundRect(x, actionY, actionWidth, 42, 6, uiColorPanel());
    gfx->drawRoundRect(x, actionY, actionWidth, 42, 6, colors[i]);
    const int chars = utf8VisibleLength(labels[i]);
    const int size = chars * 12 <= actionWidth - 4 ? 2 : 1;
    drawPageText(labels[i], x + (actionWidth - chars * 6 * size) / 2, actionY + (42 - 8 * size) / 2, colors[i], size);
  }
}

void renderCurrentUi() {
  if (uiMode == UI_MODE_WIFI_LIST) {
    renderWiFiSelectionScreen();
  } else if (uiMode == UI_MODE_WIFI_PASSWORD) {
    renderWiFiPasswordScreen();
  } else {
    renderChatScreen();
  }
}

void startWiFiSelection() {
  uiMode = UI_MODE_WIFI_LIST;
  wifiSelectedNetworkIndex = -1;
  wifiPasswordInput = configuredWifiPass;
  wifiKeyboardUppercase = false;
  wifiKeyboardSymbols = false;
  wifiStatusMessage = "Configuracion WiFi";
  wifiUiTouchDown = false;
  scanWiFiNetworks();
  renderCurrentUi();
}

bool connectSelectedWifi() {
  String ssid = configuredWifiSsid;
  if (wifiSelectedNetworkIndex >= 0 && wifiSelectedNetworkIndex < wifiNetworkCount) {
    ssid = wifiNetworkSsids[wifiSelectedNetworkIndex];
  }

  ssid.trim();
  if (ssid.length() == 0) {
    wifiStatusMessage = "Selecciona una red";
    renderCurrentUi();
    return false;
  }

  saveWiFiCredentials(ssid, wifiPasswordInput);
  wifiBackgroundStarted = false;
  wifiStatusMessage = "Conectando...";
  renderCurrentUi();

  const bool connected = connectWiFi(false);
  if (connected) {
    wifiStatusMessage = "WiFi OK";
    uiMode = UI_MODE_CHAT;
    showIdlePrompt();
    return true;
  }

  wifiStatusMessage = "Clave o WiFi incorrecta";
  uiMode = UI_MODE_WIFI_PASSWORD;
  renderCurrentUi();
  return false;
}

void maybeAutoConnectConfiguredWifi() {
  if (uiMode != UI_MODE_CHAT || appState != STATE_IDLE) {
    return;
  }
  if (WiFi.status() == WL_CONNECTED || wifiConnectAttemptInProgress) {
    return;
  }
  if (configuredWifiSsid.length() == 0) {
    startWiFiSelection();
    return;
  }
  if ((millis() - lastWifiConnectAttemptMs) < WIFI_CONNECT_RETRY_MS) {
    return;
  }

  lastWifiConnectAttemptMs = millis();
  wifiConnectAttemptInProgress = true;
  startWiFiBackground();
  wifiConnectAttemptInProgress = false;
}

bool handleWifiUiTouch() {
  const uint32_t now = millis();
  if ((now - lastTouchPollMs) < TOUCH_POLL_MS) {
    return true;
  }
  lastTouchPollMs = now;

  TouchPoint touchPoint;
  if (!readTouchPoint(touchPoint)) {
    return true;
  }

  if (!touchPoint.touched) {
    if (wifiUiTouchDown) {
      const int dx = (int)wifiUiLastX - (int)wifiUiTouchStartX;
      const int dy = (int)wifiUiLastY - (int)wifiUiTouchStartY;
      const bool isTap = abs(dx) <= TOUCH_HOLD_MOVE_TOLERANCE_PX && abs(dy) <= TOUCH_HOLD_MOVE_TOLERANCE_PX;
      wifiUiTouchDown = false;
      if (!isTap) {
        return true;
      }

      const int x = wifiUiLastX;
      const int y = wifiUiLastY;
      markUserInteraction();

      if (uiMode == UI_MODE_WIFI_LIST) {
        const int barY = gfx->height() - WIFI_ACTION_BAR_HEIGHT;
        const int buttonWidth = (gfx->width() - 30) / 2;

        if (y >= WIFI_LIST_TOP && y < barY - 4) {
          const int index = (y - WIFI_LIST_TOP) / WIFI_LIST_ROW_HEIGHT;
          if (index >= 0 && index < wifiNetworkCount) {
            wifiSelectedNetworkIndex = index;
            wifiPasswordInput = (wifiNetworkSsids[index] == configuredWifiSsid) ? configuredWifiPass : "";
            wifiStatusMessage = "Introduce la clave";
            uiMode = UI_MODE_WIFI_PASSWORD;
            renderCurrentUi();
            return true;
          }
        }

        if (y >= barY + 8 && y <= barY + 44) {
          if (x >= 10 && x <= (10 + buttonWidth)) {
            scanWiFiNetworks();
            renderCurrentUi();
            return true;
          }
          if (x >= (20 + buttonWidth) && x <= (20 + (buttonWidth * 2))) {
            if (configuredWifiSsid.length() > 0) {
              wifiSelectedNetworkIndex = -1;
              wifiPasswordInput = configuredWifiPass;
              uiMode = UI_MODE_WIFI_PASSWORD;
              wifiStatusMessage = "Usando red guardada";
              renderCurrentUi();
            }
            return true;
          }
        }
      } else if (uiMode == UI_MODE_WIFI_PASSWORD) {
        const int actionY = WIFI_KEYBOARD_TOP + (4 * (WIFI_KEY_HEIGHT + WIFI_KEY_GAP)) + 4;
        if (y >= actionY && y <= actionY + 42) {
          const int actionCount = 6;
          const int actionWidth = (gfx->width() - 24 - ((actionCount - 1) * WIFI_KEY_GAP)) / actionCount;
          const int index = (x - 12) / (actionWidth + WIFI_KEY_GAP);
          if (index >= 0 && index < actionCount) {
            switch (index) {
              case 0:
                uiMode = UI_MODE_WIFI_LIST;
                wifiStatusMessage = "Selecciona una red";
                renderCurrentUi();
                return true;
              case 1:
                wifiKeyboardUppercase = !wifiKeyboardUppercase;
                renderCurrentUi();
                return true;
              case 2:
                wifiKeyboardSymbols = !wifiKeyboardSymbols;
                renderCurrentUi();
                return true;
              case 3:
                wifiPasswordInput += " ";
                renderCurrentUi();
                return true;
              case 4:
                if (wifiPasswordInput.length() > 0) {
                  wifiPasswordInput.remove(wifiPasswordInput.length() - 1);
                }
                renderCurrentUi();
                return true;
              case 5:
                connectSelectedWifi();
                return true;
            }
          }
        }

        if (y >= WIFI_KEYBOARD_TOP && y < actionY - 4) {
          const int row = (y - WIFI_KEYBOARD_TOP) / (WIFI_KEY_HEIGHT + WIFI_KEY_GAP);
          if (row >= 0 && row < 4) {
            const String rowText = wifiKeyboardRowText(row);
            const int count = rowText.length();
            const int keyWidth = ((gfx->width() - 24) - ((count - 1) * WIFI_KEY_GAP)) / count;
            for (int col = 0; col < count; col++) {
              const int keyX = 12 + (col * (keyWidth + WIFI_KEY_GAP));
              if (x >= keyX && x <= (keyX + keyWidth)) {
                wifiPasswordInput += rowText[col];
                renderCurrentUi();
                return true;
              }
            }
          }
        }
      }
    }
    return true;
  }

  if (!wifiUiTouchDown) {
    wifiUiTouchDown = true;
    wifiUiTouchStartX = touchPoint.x;
    wifiUiTouchStartY = touchPoint.y;
  }
  wifiUiLastX = touchPoint.x;
  wifiUiLastY = touchPoint.y;
  return true;
}


