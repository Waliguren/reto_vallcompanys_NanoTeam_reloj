#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum {
  SOS_FRAME_SAMPLES = 320,
  SOS_VOICE_BANDS = 15,
  SOS_VOICE_FEATURES = SOS_VOICE_BANDS + 1,
  SOS_PATTERN_FRAMES = 32,
  SOS_MAX_VOICE_FRAMES = 150,
  SOS_ENROLLMENT_DISTANCE = 140,
  SOS_MATCH_DISTANCE_MIN = 112,
  SOS_MATCH_DISTANCE_MAX = 155,
  SOS_MATCH_DISTANCE_MARGIN = 45,
};

typedef struct {
  uint8_t duration;
  int8_t frames[SOS_PATTERN_FRAMES][SOS_VOICE_FEATURES];
} SosVoicePattern;

typedef struct {
  uint32_t startedAt;
  uint8_t repetitions;
} SosVoiceGate;

typedef struct {
  int8_t phrase[SOS_MAX_VOICE_FRAMES][SOS_VOICE_FEATURES];
  uint16_t noiseFloor;
  uint8_t warmup;
  uint8_t count;
  uint8_t quiet;
  bool oversized;
} SosVoiceListener;

void sosVoiceReset(SosVoiceListener *listener);
bool sosVoiceFeed(SosVoiceListener *listener, const int16_t samples[SOS_FRAME_SAMPLES], SosVoicePattern *pattern);
unsigned sosVoiceDistance(const SosVoicePattern *first, const SosVoicePattern *second);
bool sosVoiceRepeat(SosVoiceGate *gate, bool match, uint32_t now);

#ifdef __cplusplus
}
#endif
