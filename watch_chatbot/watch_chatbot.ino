#include "watch_app.h"
#include "watch_dashboard.h"
#include "watch_sos.h"

void setup() {
  loadWatchUiSettings();
  loadWatchSos();
  initializeWatchApplication();
  beginWatchDashboard();
  USBSerial.println("UI: NanoTeam con selector de idioma");
}

void loop() {
  handleWatchNavigation();
  runWatchApplicationLoop();
  serviceWatchDashboard();
  serviceWatchSos();
}
