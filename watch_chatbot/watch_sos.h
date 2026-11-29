#pragma once

#include <stdint.h>

enum class SosFeedback : uint8_t { None, RepeatPhrase, TimeExpired, MicrophoneError, StorageError };

struct SosStatus {
  bool trained = false;
  bool enabled = false;
  bool learning = false;
  uint8_t samples = 0;
  SosFeedback feedback = SosFeedback::None;
};

void loadWatchSos();
void serviceWatchSos();
const SosStatus& watchSosStatus();
const char *watchSosPhrase(bool englishUi);
void toggleWatchSos();
void trainWatchSos(bool english);
void cancelWatchSosTraining();
bool watchSosDemoVisible();
void closeWatchSosDemo();
