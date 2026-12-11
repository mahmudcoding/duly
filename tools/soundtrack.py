"""The demo video's sound: the voiceover in front, a quiet upbeat track and soft interface sounds under it.

    .venv/bin/python tools/soundtrack.py out/sound.wav 40 events.json

events.json: [[seconds, "click" | "pop" | "whoosh"], [seconds, "voice", "line.wav"], ...]. The music
sits 12 dB under the voice and dips 5 dB more while someone speaks. Nothing is downloaded: the
music and sounds are made from sine waves and noise, so there is no licence to worry about.
"""

from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

import numpy as np

SR = 48000
BPM = 118
BEAT = 60 / BPM
BAR = 4 * BEAT
rng = np.random.default_rng(7)

# C major, the classic upbeat C - G - Am - F, voiced close together so the chords flow
CHORDS = [(48, [64, 67, 72, 74]), (43, [62, 67, 71, 74]), (45, [64, 69, 72, 76]), (41, [65, 69, 72, 76])]
# a bright bell melody over it: (beat, note, beats), chord tones on the strong beats
MELODY = [
    [(0, 76, .5), (.5, 79, .5), (1, 81, .5), (1.5, 79, 1), (3, 76, .5), (3.5, 74, .5)],
    [(0, 74, .5), (.5, 79, .5), (1, 79, .5), (1.5, 81, .5), (2, 79, 1.5), (3.5, 74, .5)],
    [(0, 76, .5), (.5, 81, .5), (1, 84, .5), (1.5, 81, 1), (3, 79, .5), (3.5, 76, .5)],
    [(0, 81, .5), (.5, 79, .5), (1, 77, .5), (1.5, 76, 1), (3, 74, .5), (3.5, 72, .5)],
]


def hz(n: float) -> float:
    return 440.0 * 2 ** ((n - 69) / 12)


def tone(freq: float, dur: float, partials: list[float], attack: float, tau: float, release: float = 0.05) -> np.ndarray:
    t = np.arange(int(dur * SR)) / SR
    wave_ = sum(a * np.sin(2 * np.pi * freq * (k + 1) * t + k) for k, a in enumerate(partials))
    env = np.minimum(1, t / attack) * np.exp(-t / tau)
    tail = np.clip((dur - t) / release, 0, 1)
    return wave_ * env * tail


def place(track: np.ndarray, sound: np.ndarray, at: float, gain: float = 1.0, pan: float = 0.0) -> None:
    i = int(at * SR)
    if i >= track.shape[0] or i < 0:
        return
    n = min(len(sound), track.shape[0] - i)
    track[i:i + n, 0] += sound[:n] * gain * np.sqrt((1 - pan) / 2) * 1.414
    track[i:i + n, 1] += sound[:n] * gain * np.sqrt((1 + pan) / 2) * 1.414


def bandpass(x: np.ndarray, low: float, high: float, taps: int = 255) -> np.ndarray:
    n = np.arange(taps) - (taps - 1) / 2
    h = (2 * high / SR) * np.sinc(2 * high * n / SR) - (2 * low / SR) * np.sinc(2 * low * n / SR)
    return np.convolve(x, h * np.hanning(taps), mode="same")


def kick() -> np.ndarray:
    t = np.arange(int(0.35 * SR)) / SR
    freq = 46 + 74 * np.exp(-t / 0.035)
    body = np.sin(2 * np.pi * np.cumsum(freq) / SR) * np.exp(-t / 0.16)
    click = rng.standard_normal(len(t)) * np.exp(-t / 0.002) * 0.3
    return np.tanh(1.6 * (body + click))


def clap() -> np.ndarray:
    t = np.arange(int(0.3 * SR)) / SR
    noise = bandpass(rng.standard_normal(len(t)), 900, 5000)
    env = sum(np.exp(-np.clip(t - d, 0, None) / 0.008) * (t >= d) for d in (0, 0.011, 0.022)) * 0.5
    env += np.exp(-np.clip(t - 0.03, 0, None) / 0.11) * (t >= 0.03)
    body = np.sin(2 * np.pi * 190 * t) * np.exp(-t / 0.06) * 0.25
    return noise * env * 2.2 + body


def hat(length: float = 0.05) -> np.ndarray:
    t = np.arange(int(length * 2.5 * SR)) / SR
    noise = bandpass(rng.standard_normal(len(t)), 6500, 15000, 63)
    return noise * np.exp(-t / length) * 3


def reverb(x: np.ndarray, seconds: float = 1.9, mix: float = 0.22) -> np.ndarray:
    """Convolution with a decaying stereo noise tail: a soft room."""
    t = np.arange(int(seconds * SR)) / SR
    out = np.zeros_like(x)
    for ch in range(2):
        ir = bandpass(rng.standard_normal(len(t)), 150, 7000, 127) * np.exp(-t / (seconds / 6.5))
        ir[: int(0.02 * SR)] = 0  # pre-delay
        ir /= np.sqrt(np.sum(ir ** 2))
        size = 1 << int(np.ceil(np.log2(len(x) + len(ir))))
        wet = np.fft.irfft(np.fft.rfft(x[:, ch], size) * np.fft.rfft(ir, size), size)[: len(x)]
        out[:, ch] = x[:, ch] * (1 - mix) + wet * mix * 1.6
    return out


def music(length: float) -> np.ndarray:
    n = int(length * SR)
    keys, pad, pluck, bass, drums, bell = (np.zeros((n, 2)) for _ in range(6))
    final = max(BAR * 2, np.floor((length - 2.8) / BAR) * BAR)  # the last chord rings out under the end card
    bars = int(final / BAR)
    for b in range(bars + 1):
        root, notes = CHORDS[b % 4]
        start = b * BAR
        if b == bars:  # the final chord
            for k, m in enumerate(CHORDS[0][1]):
                place(keys, tone(hz(m), length - start, [1, .45, .18, .07], .004, 1.3, .6), start, .16, (k - 1.5) * .25)
            place(bass, tone(hz(CHORDS[0][0]), length - start, [1, .35, .1], .005, 1.0, .6), start, .5)
            place(drums, kick(), start, .7)
            break
        intro = b < 2
        for k, m in enumerate(notes):  # pad: soft, whole bar, detuned left and right
            for side, cents in ((-0.7, -6), (0.7, 6)):
                place(pad, tone(hz(m + cents / 100), BAR + .3, [1, .5, .33, .25, .2, .16], .35, 9, .35), start, .022, side)
        for beat, dur, vel in ((0, 1.4, 1), (1.5, .45, .7), (2.5, .45, .6), (3, .9, .8)):  # keys rhythm
            if intro and beat > 0:
                continue
            for k, m in enumerate(notes):
                place(keys, tone(hz(m), dur * BEAT + .25, [1, .45, .18, .07], .004, .55, .12), start + beat * BEAT,
                      .085 * vel, (k - 1.5) * .25)
        if not intro and ((b - 2) // 4) % 2 == 0:  # the melody, every other four bars
            for beat, m, dur in MELODY[b % 4]:
                place(bell, tone(hz(m), dur * BEAT + .5, [1, .35, .15, .08], .004, .38, .2), start + beat * BEAT, .1)
        arp = [notes[i] + 12 for i in (0, 1, 2, 3, 2, 1, 2, 3)]
        for i, m in enumerate(arp):  # pluck arpeggio in eighth notes, with an echo
            at = start + i * BEAT / 2
            p = tone(hz(m), .6, [1, 0, .11, 0, .04], .002, .14)
            pan = .5 if i % 2 else -.5
            for echo, g in enumerate((1, .38, .15)):
                place(pluck, p, at + echo * .75 * BEAT, .07 * g * (.6 if intro else 1), pan * (-1) ** echo)
        for beat, dur in ((0, 1.4), (1.5, .4), (2, 1), (3, .45), (3.5, .45)):  # bass
            m = root + (12 if beat == 3.5 else 0)
            place(bass, np.tanh(1.8 * tone(hz(m), dur * BEAT, [1, .4, .15], .004, 1.2, .04)), start + beat * BEAT,
                  .3 if intro else .42)
        if intro:
            if b == 1:
                for i in range(8):
                    place(drums, hat(), start + i * BEAT / 2, .05 + .01 * i, .3)
            continue
        for beat in range(4):
            place(drums, kick(), start + beat * BEAT, .62)
            if beat in (1, 3):
                place(drums, clap(), start + beat * BEAT, .26, .05)
        for i in range(8):
            place(drums, hat(.028 if i % 2 == 0 else .045), start + i * BEAT / 2, .032 if i % 2 == 0 else .058, .35)
        for i in range(16):  # a soft shaker in sixteenths: energy
            place(drums, hat(.012), start + i * BEAT / 4, .014 + .008 * (i % 4 == 2), -.4)

    # make room for the kick: other parts dip briefly on every beat of the main part
    t = np.arange(n) / SR
    phase = np.mod(t, BEAT)
    duck = 1 - .32 * np.exp(-phase / .11) * ((t >= 2 * BAR) & (t < final))
    wet = reverb(keys + pad + pluck * 1.1 + bell, 2.1, .3) * duck[:, None]
    mix = wet + bass * duck[:, None] + reverb(drums, .8, .1)
    fade_in = np.clip(t / .25, 0, 1)
    fade_out = np.clip((length - t) / .9, 0, 1)
    return mix * (fade_in * fade_out)[:, None]


def click() -> np.ndarray:
    t = np.arange(int(.05 * SR)) / SR
    return np.sin(2 * np.pi * 2900 * t) * np.exp(-t / .006) * .7 + bandpass(rng.standard_normal(len(t)), 2000, 9000, 63) * np.exp(-t / .0015)


def pop() -> np.ndarray:
    t = np.arange(int(.16 * SR)) / SR
    freq = 760 + 560 * (1 - np.exp(-t / .03))
    phase = 2 * np.pi * np.cumsum(freq) / SR
    return (np.sin(phase) + .22 * np.sin(2 * phase)) * np.minimum(1, t / .003) * np.exp(-t / .055)


def whoosh() -> np.ndarray:
    t = np.arange(int(.55 * SR)) / SR
    swell = np.sin(np.pi * t / t[-1]) ** 2
    low = bandpass(rng.standard_normal(len(t)), 300, 1800)
    high = bandpass(rng.standard_normal(len(t)), 1800, 7000)
    mixk = t / t[-1]
    return (low * (1 - mixk) + high * mixk) * swell * 1.6


def smooth(x: np.ndarray, n: int) -> np.ndarray:
    """Moving average over n samples (fast, with cumulative sums)."""
    c = np.cumsum(np.insert(x, 0, 0.0))
    y = (c[n:] - c[:-n]) / n
    pad = n // 2
    return np.concatenate([np.full(pad, y[0]), y, np.full(len(x) - len(y) - pad, y[-1])])


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(x ** 2)) + 1e-12)


def read_voice(path: str) -> np.ndarray:
    with wave.open(path) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(float) / 32768
        if w.getnchannels() == 2:
            x = x.reshape(-1, 2).mean(axis=1)
    return x


MUSIC_DB, DUCK_DB = -12.0, -5.0  # the music under the voice, and how much more it dips while someone speaks


def main() -> None:
    out, length = Path(sys.argv[1]), float(sys.argv[2])
    events = json.loads(Path(sys.argv[3]).read_text()) if len(sys.argv) > 3 else []
    print(f"music: {length:.1f} s at {BPM} BPM", flush=True)
    ref = 10 ** (-17 / 20)
    track = music(length)
    track *= ref / rms(track)
    voice, sfx = np.zeros_like(track), np.zeros_like(track)
    sounds = {"click": (click(), .14), "pop": (pop(), .16), "whoosh": (whoosh(), .07)}
    for at, kind, *rest in events:
        if kind == "voice":
            clip = read_voice(rest[0])
            place(voice, clip * ref / rms(clip), at)
        else:
            sound, gain = sounds[kind]
            place(sfx, sound, at, gain)
    lines = sum(1 for e in events if e[1] == "voice")
    print(f"voice: {lines} lines; sounds: {len(events) - lines}", flush=True)
    speaking = smooth(np.abs(voice[:, 0]), int(.05 * SR)) > 10 ** (-40 / 20)
    speaking = smooth(speaking.astype(float), int(.4 * SR)) > 0  # bridge the short pauses between words
    ramp = smooth(speaking.astype(float), int(.2 * SR))
    track *= (10 ** ((MUSIC_DB + DUCK_DB * ramp) / 20))[:, None]
    if lines:
        talk = np.abs(voice[:, 0]) > 0
        print(f"levels: voice {20 * np.log10(rms(voice[talk, 0])):.1f} dB, music under it "
              f"{20 * np.log10(rms(track[speaking, 0])):.1f} dB, music alone {20 * np.log10(rms(track[~speaking, 0])):.1f} dB", flush=True)
    mix = track + voice + sfx
    peak = np.max(np.abs(mix))
    mix = np.tanh(mix * (.95 / peak)) / np.tanh(.95)  # soft limit
    mix *= 10 ** ((-1.5 if lines else -6) / 20) / np.max(np.abs(mix))  # music alone: about -16 LUFS, not loud
    pcm = (np.clip(mix, -1, 1) * 32767).astype("<i2")
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    print(f"saved {out}", flush=True)


if __name__ == "__main__":
    main()
