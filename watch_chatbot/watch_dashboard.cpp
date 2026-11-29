#include "watch_app.h"
#include "watch_dashboard.h"

#include <vector>

#if defined(__GNUC__) && __GNUC__ >= 12
#pragma GCC optimize ("Oz")
#endif

namespace {
constexpr const char *replyMarker = "\n[[NTD1]]";
constexpr size_t maxPacketSize = 3600;
constexpr unsigned maxRows = 24;

struct Section {
  char key;
  int total = -1;
  unsigned start = 0;
  bool limited = false;
  std::vector<DashboardItem> items;
};

Section home{'h'}, alerts{'a'}, upcoming{'u'}, history{'c'}, orders{'o'}, incidents{'i'}, pending{'p'}, resolved{'r'};
Section *const sections[] = {&home, &alerts, &upcoming, &history, &orders, &incidents, &pending, &resolved};
DashboardView selected = DashboardView::Home;
unsigned selectedIndex = 0;
String requestedSpeech;
String announcedReminder;

Section *sectionFor(DashboardView view) {
  switch (view) {
    case DashboardView::Home: return &home;
    case DashboardView::Upcoming: return &upcoming;
    case DashboardView::AlertHistory: return &history;
    case DashboardView::Orders: return &orders;
    case DashboardView::Incidents: return &incidents;
    case DashboardView::Pending: return &pending;
    case DashboardView::Resolved: return &resolved;
    default: return nullptr;
  }
}

String sectionPath(char key) {
  return String("/nt-") + DEVICE_ID + "-" + key + ".json";
}

String speechPath(const String& id) {
  // Fold the device and reminder identifiers into a fixed, filesystem-safe name.
  uint64_t hash = 14695981039346656037ULL;
  const String label = String(DEVICE_ID) + ":" + id;
  for (unsigned i = 0; i < label.length(); ++i) {
    hash ^= static_cast<uint8_t>(label[i]);
    hash *= 1099511628211ULL;
  }
  char name[28];
  snprintf(name, sizeof(name), "/nt-%016llx.wav", static_cast<unsigned long long>(hash));
  return String(name);
}

void saveWindow(JsonArrayConst window, char key) {
  if (!sdCardReady) return;
  const String path = sectionPath(key);
  const String temporary = path + ".tmp";
  File file = SD_MMC.open(temporary, FILE_WRITE);
  if (!file) return;
  String content;
  serializeJson(window, content);
  const size_t written = file.print(content);
  file.close();
  if (written == content.length()) {
    SD_MMC.remove(path);
    SD_MMC.rename(temporary, path);
  }
  SD_MMC.remove(temporary);
}

bool applyWindow(JsonArrayConst window, bool save) {
  if (window.size() != 5 || !window[1].is<int>() || !window[2].is<unsigned>()) return false;
  const char *name = window[0] | "";
  if (!name[0] || name[1]) return false;
  Section *target = nullptr;
  for (auto *section : sections) {
    if (section->key == name[0]) target = section;
  }
  const int total = window[1].as<int>();
  const unsigned start = window[2].as<unsigned>();
  const auto rows = window[3].as<JsonArrayConst>();
  if (!target || total < 0 || rows.isNull() || rows.size() > maxRows ||
      start > static_cast<unsigned>(total) || rows.size() > static_cast<unsigned>(total) - start) return false;

  std::vector<DashboardItem> items;
  items.reserve(rows.size());
  for (JsonArrayConst row : rows) {
    if (row.size() != 6 || !row[5].is<int64_t>()) return false;
    items.push_back({row[0] | "", row[1] | "", row[2] | "", row[3] | "", row[4] | "", row[5].as<time_t>()});
  }
  target->total = total;
  target->start = start;
  target->limited = window[4] | false;
  target->items.swap(items);
  if (save) saveWindow(window, target->key);
  return true;
}

void saveAlertAudio(const String& id, const String& source) {
  if (!sdCardReady || id.isEmpty() || id.length() > 128 || source.isEmpty()) return;
  File input = SD_MMC.open(source, FILE_READ);
  constexpr size_t maxSpeechBytes = 2 * 1024 * 1024;
  if (!input || input.size() <= WAV_HEADER_SIZE || input.size() > maxSpeechBytes) return;
  uint8_t buffer[1024];
  if (input.read(buffer, 12) != 12 || memcmp(buffer, "RIFF", 4) || memcmp(buffer + 8, "WAVE", 4) || !input.seek(0)) return;
  const String path = speechPath(id);
  File output = SD_MMC.open("/nt-speech.tmp", FILE_WRITE);
  if (!output) return;
  size_t remaining = input.size();
  while (remaining) {
    const size_t chunk = min(remaining, sizeof(buffer));
    if (input.read(buffer, chunk) != chunk || output.write(buffer, chunk) != chunk) break;
    remaining -= chunk;
  }
  output.close();
  if (!remaining) {
    SD_MMC.remove(path);
    SD_MMC.rename("/nt-speech.tmp", path);
  }
  SD_MMC.remove("/nt-speech.tmp");
}

bool hasAlertAudio(const String& id) {
  return sdCardReady && !id.isEmpty() && SD_MMC.exists(speechPath(id));
}
}  // namespace

void beginWatchDashboard() {
  if (!initSdCard()) return;
  for (auto *section : sections) {
    File file = SD_MMC.open(sectionPath(section->key), FILE_READ);
    if (!file || file.size() > maxPacketSize) continue;
    const String content = file.readString();
    JsonDocument document;
    if (!deserializeJson(document, content)) {
      applyWindow(document.as<JsonArrayConst>(), false);
    }
  }
  // The earlier cache contains both groups, with upcoming entries first.
  if (alerts.total >= 0 && alerts.start == 0 && alerts.items.size() == static_cast<unsigned>(alerts.total)) {
    const bool restoreUpcoming = upcoming.total < 0;
    const bool restoreHistory = history.total < 0;
    for (auto& item : alerts.items) {
      if (item.due > 0 && restoreUpcoming) upcoming.items.push_back(std::move(item));
      else if (item.due == 0 && restoreHistory) history.items.push_back(std::move(item));
    }
    if (restoreUpcoming) upcoming.total = upcoming.items.size();
    if (restoreHistory) history.total = history.items.size();
  }
  renderChatScreen();
}

DashboardSnapshot watchDashboardAt(unsigned index) {
  DashboardSnapshot result;
  if (selected == DashboardView::Statistics) {
    result.orders = orders.total;
    result.pending = pending.total;
    result.resolved = resolved.total;
    return result;
  }
  const auto *section = sectionFor(selected);
  if (!section || section->total < 0) return result;
  result.status = DashboardStatus::Ready;
  result.total = section->total;
  result.limited = section->limited;
  if (selected == DashboardView::Home) {
    const time_t now = time(nullptr);
    if (now < 1700000000) result.status = DashboardStatus::Unsynced;
    else for (unsigned i = 0; i < section->items.size() && result.count < 2; ++i) {
      const auto& item = section->items[i];
      if (item.due >= now) {
        result.positions[result.count] = i;
        result.items[result.count++] = item;
      }
    }
    return result;
  }
  if (result.total) {
    result.index = min(index, result.total - 1);
    if (result.index >= section->start && result.index - section->start < section->items.size()) {
      result.items[result.count++] = section->items[result.index - section->start];
    } else {
      result.status = DashboardStatus::MissingPage;
    }
  }
  return result;
}

DashboardSnapshot watchDashboard() {
  return watchDashboardAt(selectedIndex);
}

void selectWatchDashboard(DashboardView view, unsigned index) {
  selected = view;
  selectedIndex = index;
}

unsigned firstCachedDashboardIndex(DashboardView view) {
  const auto *section = sectionFor(view);
  return section ? section->start : 0;
}

String acceptWatchReply(const String& reply, const String& wavPath) {
  const int marker = reply.indexOf(replyMarker);
  if (marker < 0) return reply;
  const unsigned start = marker + strlen(replyMarker);
  if (reply.length() - start <= maxPacketSize) {
    const String contents = reply.substring(start);
    JsonDocument data;
    if (!deserializeJson(data, contents) && data.is<JsonObject>()) {
      for (JsonArrayConst window : data["s"].as<JsonArrayConst>()) {
        applyWindow(window, true);
      }
      saveAlertAudio(data["v"] | "", wavPath);
    }
  }
  return reply.substring(0, marker);
}

bool queueAlertSpeech(const DashboardItem& item) {
  if (!hasAlertAudio(item.id)) return false;
  requestedSpeech = item.id;
  return true;
}

void serviceWatchDashboard() {
  if (!reminderOverlay.visible) announcedReminder = "";
  if (appState != STATE_IDLE || uiMode != UI_MODE_CHAT || screenLocked || recordButton.isPressed() || powerButton.isPressed()) return;
  const bool alarm = reminderOverlay.visible;
  String id = requestedSpeech;
  if (alarm) {
    id = reminderOverlay.reminderId;
    if (announcedReminder == id) return;
    announcedReminder = id;
  }
  requestedSpeech = "";
  if (!hasAlertAudio(id)) return;
  markUserInteraction();
  bool stopped = false;
  playWavFileFromSd(speechPath(id).c_str(), false, "", &stopped);
  if (alarm && reminderOverlay.visible) {
    if (stopped) dismissReminderOverlay(true);
    else lastReminderTonePlayedMs = millis();
  }
  shutdownAudioForIdle();
  markUserInteraction();
}
