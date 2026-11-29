#include "watch_app.h"
#include "watch_sos.h"
#include "watch_sos_voice.h"

#if defined(__GNUC__) && __GNUC__ >= 12
#pragma GCC optimize ("Oz")
#endif

namespace {
constexpr uint32_t legacyProfileVersion = 0x31534f53;
constexpr uint32_t profileVersion = 0x32534f53;
constexpr uint8_t sampleCount = 3;
constexpr uint32_t lessonDuration = 45000;
constexpr uint32_t cooldownDuration = 10000;
constexpr uint32_t microphoneRetry = 2500;

struct SosProfile {
  uint32_t version = 0;
  uint8_t tolerance = 0;
  uint8_t enabled = 0;
  SosVoicePattern patterns[sampleCount]{};
  // Store the phrase language in the old format's trailing padding.
  uint8_t englishPhrase = 0;
};
static_assert(sizeof(SosProfile) == 1548, "Keep the stored SOS profile layout compatible");

SosStatus status;
SosProfile profile;
SosVoicePattern lesson[sampleCount];
SosVoiceListener listener;
int16_t input[SOS_FRAME_SAMPLES * 2];
size_t inputBytes = 0;
SosVoiceGate gate;
uint32_t lessonEnd = 0;
uint32_t demoEnd = 0;
uint32_t cooldownEnd = 0;
uint32_t retryAt = 0;
uint32_t lastFrameAt = 0;
bool passiveMic = false;
bool englishLesson = false;

bool deadlineReached(uint32_t now, uint32_t deadline) {
  return deadline && static_cast<int32_t>(now - deadline) >= 0;
}

bool writeProfile(const SosProfile& next) {
  if (!preferences.begin("nanoteam-sos", false)) return false;
  const bool saved = preferences.putBytes("perfil", &next, sizeof(next)) == sizeof(next);
  preferences.end();
  return saved;
}

void clearRecognition() {
  gate.repetitions = 0;
  inputBytes = 0;
  sosVoiceReset(&listener);
}

void stopPassiveMic() {
  if (passiveMic && appState == STATE_IDLE && !reminderOverlay.visible) shutdownAudioForIdle();
  passiveMic = false;
  clearRecognition();
}

void triggerDemo() {
  clearRecognition();
  passiveMic = false;
  demoEnd = millis() + 15000;
  markUserInteraction();
  if (screenLocked) unlockScreen();
  else renderChatScreen();
  USBSerial.println("SOS: simulación local activada");
  const String path = reminderTonePathForName(DEFAULT_REMINDER_TONE_NAME);
  if (sdCardReady && SD_MMC.exists(path)) playWavFileFromSd(path.c_str(), false, "");
  shutdownAudioForIdle();
}

void acceptLessonSample(const SosVoicePattern& candidate) {
  for (uint8_t i = 0; i < status.samples; ++i) {
    if (sosVoiceDistance(&lesson[i], &candidate) > SOS_ENROLLMENT_DISTANCE) {
      status.feedback = SosFeedback::RepeatPhrase;
      renderChatScreen();
      return;
    }
  }
  status.feedback = SosFeedback::None;
  lesson[status.samples++] = candidate;
  if (status.samples == sampleCount) {
    unsigned disagreement = 0;
    for (uint8_t i = 0; i < sampleCount; ++i) {
      for (uint8_t j = 0; j < i; ++j) {
        disagreement = max(disagreement, sosVoiceDistance(&lesson[i], &lesson[j]));
      }
    }
    SosProfile next;
    next.version = profileVersion;
    next.tolerance = constrain(disagreement + SOS_MATCH_DISTANCE_MARGIN,
                               SOS_MATCH_DISTANCE_MIN, SOS_MATCH_DISTANCE_MAX);
    next.enabled = 1;
    next.englishPhrase = englishLesson;
    memcpy(next.patterns, lesson, sizeof(lesson));
    if (writeProfile(next)) {
      profile = next;
      status.trained = true;
      status.enabled = true;
    } else {
      status.feedback = SosFeedback::StorageError;
    }
    status.learning = false;
    clearRecognition();
  }
  renderChatScreen();
}

void acceptCandidate(const SosVoicePattern& candidate, uint32_t now) {
  if (status.learning) {
    acceptLessonSample(candidate);
    return;
  }
  unsigned matches = 0;
  for (const auto& reference : profile.patterns) {
    if (sosVoiceDistance(&reference, &candidate) <= profile.tolerance) ++matches;
  }
  if (sosVoiceRepeat(&gate, matches >= 2, now)) triggerDemo();
}

bool ensurePassiveMic(uint32_t now) {
  if (passiveMic && audioReady) return true;
  if (retryAt && !deadlineReached(now, retryAt)) return false;
  if (!initAudioHardware() || !i2s.rxChan()) {
    retryAt = now + microphoneRetry;
    if (status.feedback != SosFeedback::MicrophoneError) {
      status.feedback = SosFeedback::MicrophoneError;
      renderChatScreen();
    }
    return false;
  }
  retryAt = 0;
  passiveMic = true;
  lastFrameAt = now;
  clearRecognition();
  if (status.feedback == SosFeedback::MicrophoneError) {
    status.feedback = SosFeedback::None;
    renderChatScreen();
  }
  return true;
}
}  // namespace

void loadWatchSos() {
  if (!preferences.begin("nanoteam-sos", true)) return;
  const size_t bytes = preferences.getBytesLength("perfil");
  const bool loaded = bytes == sizeof(profile) && preferences.getBytes("perfil", &profile, sizeof(profile)) == bytes;
  preferences.end();
  if (!loaded || (profile.version != profileVersion && profile.version != legacyProfileVersion) ||
      profile.tolerance < SOS_MATCH_DISTANCE_MIN || profile.tolerance > SOS_MATCH_DISTANCE_MAX) return;
  if (profile.version == legacyProfileVersion) {
    profile.version = profileVersion;
    profile.englishPhrase = 0;
  }
  status.trained = true;
  status.enabled = profile.enabled == 1;
}

const SosStatus& watchSosStatus() {
  return status;
}

const char *watchSosPhrase(bool englishUi) {
  const bool english = status.learning ? englishLesson : status.trained ? profile.englishPhrase == 1 : englishUi;
  return english ? "Simulate emergency" : "Simular emergencia";
}

void toggleWatchSos() {
  if (status.learning || !status.trained) return;
  SosProfile next = profile;
  next.enabled = !status.enabled;
  if (writeProfile(next)) {
    profile = next;
    status.enabled = next.enabled;
    status.feedback = SosFeedback::None;
    if (!status.enabled) stopPassiveMic();
  } else {
    status.feedback = SosFeedback::StorageError;
  }
  renderChatScreen();
}

void trainWatchSos(bool english) {
  if (status.learning) {
    cancelWatchSosTraining();
    renderChatScreen();
    return;
  }
  status.learning = true;
  englishLesson = english;
  status.samples = 0;
  status.feedback = SosFeedback::None;
  lessonEnd = millis() + lessonDuration;
  retryAt = 0;
  clearRecognition();
  renderChatScreen();
}

void cancelWatchSosTraining() {
  if (!status.learning) return;
  status.learning = false;
  status.samples = 0;
  status.feedback = SosFeedback::None;
  lessonEnd = 0;
  clearRecognition();
}

bool watchSosDemoVisible() {
  return demoEnd != 0;
}

void closeWatchSosDemo() {
  if (!demoEnd) return;
  demoEnd = 0;
  cooldownEnd = millis() + cooldownDuration;
  renderChatScreen();
}

void serviceWatchSos() {
  const uint32_t now = millis();
  if (demoEnd) {
    if (deadlineReached(now, demoEnd)) closeWatchSosDemo();
    return;
  }
  if (deadlineReached(now, cooldownEnd)) cooldownEnd = 0;
  if (status.learning && deadlineReached(now, lessonEnd)) {
    status.learning = false;
    status.samples = 0;
    status.feedback = SosFeedback::TimeExpired;
    clearRecognition();
    renderChatScreen();
  }
  if (appState != STATE_IDLE || reminderOverlay.visible || uiMode != UI_MODE_CHAT ||
      (!status.learning && (!status.enabled || cooldownEnd))) {
    if (passiveMic) stopPassiveMic();
    return;
  }
  if (!ensurePassiveMic(now)) return;
  if (now - lastFrameAt > 160) {
    clearRecognition();
    lastFrameAt = now;
  }

  const size_t channelCount = audioChannelCount == 2 ? 2 : 1;
  const size_t frameBytes = SOS_FRAME_SAMPLES * channelCount * sizeof(int16_t);
  size_t received = 0;
  // The raw read preserves a partial DMA frame on a zero-timeout call.
  i2s_channel_read(i2s.rxChan(), reinterpret_cast<uint8_t *>(input) + inputBytes,
                   frameBytes - inputBytes, &received, 0);
  inputBytes += received;
  if (inputBytes != frameBytes) return;
  inputBytes = 0;
  lastFrameAt = now;
  if (channelCount == 2) {
    for (size_t i = 0; i < SOS_FRAME_SAMPLES; ++i) {
      input[i] = (static_cast<int>(input[2 * i]) + input[2 * i + 1]) / 2;
    }
  }
  SosVoicePattern candidate;
  if (sosVoiceFeed(&listener, input, &candidate)) acceptCandidate(candidate, now);
}
