#pragma once

#include <Arduino.h>

enum class DashboardView : uint8_t { None, Home, Statistics, Upcoming, AlertHistory, Incidents, Pending, Resolved, Orders };
enum class DashboardStatus : uint8_t { Unsynced, Ready, MissingPage };

struct DashboardItem {
  String id;
  String title;
  String detail;
  String date;
  String status;
  time_t due = 0;
};

struct DashboardSnapshot {
  DashboardStatus status = DashboardStatus::Unsynced;
  unsigned index = 0;
  unsigned total = 0;
  int orders = -1;
  int pending = -1;
  int resolved = -1;
  bool limited = false;
  uint8_t count = 0;
  unsigned positions[2]{};
  DashboardItem items[2];
};

DashboardSnapshot watchDashboard();
DashboardSnapshot watchDashboardAt(unsigned index);
void selectWatchDashboard(DashboardView view, unsigned index = 0);
unsigned firstCachedDashboardIndex(DashboardView view);
void beginWatchDashboard();
void serviceWatchDashboard();
String acceptWatchReply(const String& reply, const String& wavPath);
bool queueAlertSpeech(const DashboardItem& item);
