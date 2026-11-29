#include "watch_app.h"
#include "watch_dashboard.h"

void setup() {
  loadWatchPalette();
  initializeWatchApplication();
  beginWatchDashboard();
  USBSerial.println("UI: NanoTeam con Ajustes");
}

void loop() {
  handleWatchNavigation();
  runWatchApplicationLoop();
  serviceWatchDashboard();
}
