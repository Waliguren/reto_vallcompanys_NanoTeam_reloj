#include "watch_sos_voice.h"

#include <string.h>

enum { WARMUP_FRAMES = 15, MIN_VOICE_FRAMES = 26, QUIET_FRAMES = 12, WARP_RADIUS = 5, FFT_SAMPLES = 256 };

static int absValue(int sample) { return sample < 0 ? -sample : sample; }

static int logEnergy(uint32_t energy) {
  const uint32_t power = energy + 1;
  uint32_t remaining = power;
  int level = 0;
  while ((remaining >>= 1) != 0) ++level;
  const unsigned fractional = level >= 3 ? power >> (level - 3) : power << (3 - level);
  return (level * 8) + (fractional & 7);
}

void sosVoiceReset(SosVoiceListener *listener) {
  listener->noiseFloor = 0;
  listener->warmup = WARMUP_FRAMES;
  listener->count = 0;
  listener->quiet = 0;
  listener->oversized = false;
}

static int sineQ15(unsigned angle) {
  static const int16_t quarter[65] = {
    0, 804, 1608, 2410, 3212, 4011, 4808, 5602, 6393, 7179, 7962, 8739,
    9512, 10278, 11039, 11793, 12539, 13279, 14010, 14732, 15446, 16151, 16846, 17530,
    18204, 18868, 19519, 20159, 20787, 21403, 22005, 22594, 23170, 23731, 24279, 24811,
    25329, 25832, 26319, 26790, 27245, 27683, 28105, 28510, 28898, 29268, 29621, 29956,
    30273, 30571, 30852, 31113, 31356, 31580, 31785, 31971, 32137, 32285, 32412, 32521,
    32609, 32678, 32728, 32757, 32767,
  };
  const unsigned phase = angle & 127;
  const int magnitude = quarter[phase <= 64 ? phase : 128 - phase];
  return angle & 128 ? -magnitude : magnitude;
}

static void spectralFeatures(const int16_t *samples, int8_t *output) {
  // Window and pre-emphasize a 16 ms block. The surrounding 20 ms frame is used for activity detection.
  int32_t real[FFT_SAMPLES], imag[FFT_SAMPLES] = {0};
  unsigned reversed = 0;
  int previous = 0;
  for (unsigned i = 0; i < FFT_SAMPLES; ++i) {
    const int current = samples[i] / 2;
    const int window = (32768 - sineQ15(i + 64)) / 2;
    real[reversed] = (current - (3 * previous) / 4) * window / 32768;
    previous = current;
    unsigned bit = FFT_SAMPLES / 2;
    while (reversed & bit) {
      reversed ^= bit;
      bit >>= 1;
    }
    reversed ^= bit;
  }
  for (unsigned width = 2; width <= FFT_SAMPLES; width *= 2) {
    for (unsigned j = 0; j < width / 2; ++j) {
      const unsigned angle = j * FFT_SAMPLES / width;
      const int wr = sineQ15(angle + 64), wi = -sineQ15(angle);
      for (unsigned i = j; i < FFT_SAMPLES; i += width) {
        const unsigned k = i + width / 2;
        const int tr = (wr * real[k] - wi * imag[k]) / 32768;
        const int ti = (wr * imag[k] + wi * real[k]) / 32768;
        real[k] = (real[i] - tr) / 2;
        imag[k] = (imag[i] - ti) / 2;
        real[i] = (real[i] + tr) / 2;
        imag[i] = (imag[i] + ti) / 2;
      }
    }
  }
  // At 16 kHz the 256-point bins are 62.5 Hz apart. The bands widen towards high frequencies.
  static const uint8_t edges[] = {2, 4, 6, 8, 11, 14, 18, 23, 29, 37, 46, 57, 70, 85, 103, 125};
  int energies[SOS_VOICE_BANDS];
  int mean = 0;
  for (int band = 0; band < SOS_VOICE_BANDS; ++band) {
    uint32_t power = 0;
    for (int bin = edges[band]; bin < edges[band + 1]; ++bin) power += real[bin] * real[bin] + imag[bin] * imag[bin];
    energies[band] = logEnergy(power);
    mean += energies[band];
  }
  mean /= SOS_VOICE_BANDS;
  for (int band = 0; band < SOS_VOICE_BANDS; ++band) {
    const int contrast = energies[band] - mean;
    output[band] = contrast < -100 ? -100 : contrast > 100 ? 100 : contrast;
  }
}

static void normalizePhrase(const SosVoiceListener *listener, uint8_t duration, SosVoicePattern *pattern) {
  int peak = 0;
  for (int i = 0; i < duration; ++i) {
    const int level = listener->phrase[i][SOS_VOICE_BANDS];
    if (level > peak) peak = level;
  }
  pattern->duration = duration;
  for (int i = 0; i < SOS_PATTERN_FRAMES; ++i) {
    const unsigned index = (unsigned)i * (duration - 1) / (SOS_PATTERN_FRAMES - 1);
    memcpy(pattern->frames[i], listener->phrase[index], SOS_VOICE_BANDS);
    pattern->frames[i][SOS_VOICE_BANDS] = listener->phrase[index][SOS_VOICE_BANDS] - peak;
  }
}

bool sosVoiceFeed(SosVoiceListener *listener, const int16_t samples[SOS_FRAME_SAMPLES], SosVoicePattern *pattern) {
  int32_t sum = 0;
  for (int i = 0; i < SOS_FRAME_SAMPLES; ++i) sum += samples[i];
  const int center = sum / SOS_FRAME_SAMPLES;
  unsigned peakSum = 0;
  for (int i = 0; i < SOS_FRAME_SAMPLES; ++i) peakSum += absValue(samples[i] - center);
  const unsigned amplitude = peakSum / (SOS_FRAME_SAMPLES * 32);
  // Keep the noise floor in sixteenths so quiet-room updates do not round away.
  if (listener->warmup || (listener->count == 0 && amplitude * 16 <= listener->noiseFloor * 2 + 48)) {
    if (listener->warmup == WARMUP_FRAMES) listener->noiseFloor = amplitude * 16;
    else listener->noiseFloor = (listener->noiseFloor * 15 + amplitude * 16) / 16;
  }
  if (listener->warmup) {
    --listener->warmup;
    return false;
  }
  const bool speech = amplitude >= 4 && amplitude * 16 > listener->noiseFloor * 2 + 24;
  if (listener->count == 0 && !speech && !listener->oversized) return false;
  listener->quiet = speech ? 0 : listener->quiet + 1;
  if (listener->quiet == QUIET_FRAMES) {
    const int duration = (int)listener->count - (QUIET_FRAMES - 1);
    const bool complete = !listener->oversized && duration >= MIN_VOICE_FRAMES;
    listener->count = 0;
    listener->quiet = 0;
    listener->oversized = false;
    if (complete) normalizePhrase(listener, duration, pattern);
    return complete;
  }
  if (listener->count == SOS_MAX_VOICE_FRAMES) {
    listener->oversized = true;
    return false;
  }

  int8_t *frame = listener->phrase[listener->count++];
  spectralFeatures(samples, frame);
  frame[SOS_VOICE_BANDS] = logEnergy(amplitude);
  return false;
}

static unsigned distanceFrom(const SosVoicePattern *first, const SosVoicePattern *second, int offset) {
  // Dynamic time warping over a bounded window tolerates uneven speech cadence.
  uint32_t cost[2][SOS_PATTERN_FRAMES + 1];
  const uint32_t unreachable = 60000;
  for (int j = 0; j <= SOS_PATTERN_FRAMES; ++j) cost[0][j] = j == 0 ? 0 : unreachable;
  const int length = SOS_PATTERN_FRAMES - offset;
  for (int i = 1; i <= length; ++i) {
    uint32_t *previous = cost[(i - 1) & 1];
    uint32_t *current = cost[i & 1];
    for (int j = 0; j <= SOS_PATTERN_FRAMES; ++j) current[j] = unreachable;
    const int start = i > WARP_RADIUS ? i - WARP_RADIUS : 1;
    const int end = i + WARP_RADIUS < length ? i + WARP_RADIUS : length;
    for (int j = start; j <= end; ++j) {
      uint32_t best = previous[j - 1] < previous[j] ? previous[j - 1] : previous[j];
      if (current[j - 1] < best) best = current[j - 1];
      for (int band = 0; band < SOS_VOICE_FEATURES; ++band) {
        best += absValue(first->frames[offset + i - 1][band] - second->frames[offset + j - 1][band]);
      }
      current[j] = best;
    }
  }
  return cost[length & 1][length] * 10 / (length * SOS_VOICE_FEATURES);
}

unsigned sosVoiceDistance(const SosVoicePattern *first, const SosVoicePattern *second) {
  if (first->duration * 4 < second->duration * 3 || second->duration * 4 < first->duration * 3) return 255;
  const unsigned whole = distanceFrom(first, second, 0);
  const unsigned ending = distanceFrom(first, second, SOS_PATTERN_FRAMES / 2);
  // A shared opening word should not match when the ending is different.
  return ending > whole + 6 ? ending - 6 : whole;
}

bool sosVoiceRepeat(SosVoiceGate *gate, bool match, uint32_t now) {
  if (!match) {
    gate->repetitions = 0;
    return false;
  }
  if (!gate->repetitions || now - gate->startedAt >= 12000) {
    gate->startedAt = now;
    gate->repetitions = 0;
  }
  if (++gate->repetitions < 3) return false;
  gate->repetitions = 0;
  return true;
}
