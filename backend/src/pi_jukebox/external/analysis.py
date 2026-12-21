"""Bounded stereo analysis for displays, running only on the capture thread."""

from collections import deque
from statistics import median

import numpy as np
from numpy.typing import NDArray

from pi_jukebox.config import Settings

RESOLUTIONS = (8, 16, 32, 64)


class Tempo:
    """Energy-rise onsets and a robust estimate of recent inter-onset intervals."""

    def __init__(self) -> None:
        self.envelope = 0.0
        self.last: float | None = None
        self.intervals: deque[float] = deque(maxlen=8)
        self.timestamp: int | None = None

    def update(self, rms: float, elapsed: float, timestamp: int) -> dict:
        gap = elapsed - self.last if self.last is not None else None
        if gap is not None and gap > 2:
            self.last = self.timestamp = gap = None
            self.intervals.clear()
        if rms > max(0.008, self.envelope * 1.7) and (gap is None or gap >= 0.26):
            if gap is not None:
                if gap <= 1.5:
                    self.intervals.append(gap)
                else:
                    self.intervals.clear()
            self.last, self.timestamp = elapsed, timestamp
        self.envelope += (0.45 if rms > self.envelope else 0.12) * (rms - self.envelope)
        bpm, confidence = None, 0.0
        if len(self.intervals) >= 3:
            period = median(self.intervals)
            matches = [i for i in self.intervals if abs(i - period) < 0.09 * period]
            confidence = len(matches) / max(5, len(self.intervals))
            if confidence >= 0.6:
                bpm = round(60 * len(matches) / sum(matches), 1)
        return {"onset_ms": self.timestamp, "bpm": bpm, "confidence": round(confidence, 2)}


def levels(samples: NDArray) -> dict:
    rms = float(np.sqrt(np.mean(samples**2)))
    peak = float(np.max(np.abs(samples)))
    return {
        "rms": round(min(1, rms), 6),
        "peak": round(min(1, peak), 6),
        "rms_dbfs": round(float(20 * np.log10(max(1e-6, rms))), 2),
        "peak_dbfs": round(float(20 * np.log10(max(1e-6, peak))), 2),
    }


class DisplayAnalysis:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        size = settings.visualiser_fft_size
        self.window = np.hanning(size).astype(np.float32)[:, None]
        self.scale = 2 / (size * float(np.sum(self.window**2)))
        self.previous_ms = None
        self.history = np.zeros((size, 2), dtype=np.float32)
        self.tempo = Tempo()
        self.elapsed = 0.0
        self.smoothing = {n: np.zeros(n) for n in RESOLUTIONS}
        # Fractional bin overlap avoids empty low bands at high display resolutions.
        hz = settings.visualiser_sample_rate / size
        edges = np.geomspace(
            settings.visualiser_min_frequency, settings.visualiser_max_frequency, 65
        )
        limits = np.clip(edges / hz + 0.5, 0, size // 2 + 1)
        self.indices = limits.astype(int)
        self.fractions = limits - self.indices

    def analyse(self, samples: NDArray, timestamp: int) -> dict:
        if self.previous_ms is not None and timestamp - self.previous_ms > 750:
            self.tempo = Tempo()
            self.history.fill(0)
            for band in self.smoothing.values():
                band.fill(0)
        self.previous_ms = timestamp
        if not np.isfinite(samples).all():
            samples = np.nan_to_num(samples, nan=0.0, posinf=0.0, neginf=0.0)
        mono = samples.ndim == 1
        if mono:
            samples = samples[:, None]
        hop = len(samples)
        self.elapsed += hop / self.settings.visualiser_sample_rate
        self.history[:-hop] = self.history[hop:]
        self.history[-hop:] = samples
        spectrum = np.fft.rfft(self.history * self.window, axis=0)
        power = np.mean(np.abs(spectrum) ** 2, axis=1) * self.scale
        cumulative = np.cumsum(power)
        boundaries = cumulative[self.indices - 1] + self.fractions * power[self.indices]
        bands = {}
        for count, smoothed in self.smoothing.items():
            energy = np.maximum(0, np.diff(boundaries[:: 64 // count]))
            db = 10 * np.log10(np.maximum(energy, 1e-12))
            low = self.settings.visualiser_quiet_threshold_db
            targets = np.clip((db - low) / (self.settings.visualiser_headroom_db - low), 0, 1)
            smoothed += (targets - smoothed) * np.where(targets > smoothed, 0.72, 0.32)
            bands[count] = smoothed.round(4).tolist()
        mix = levels(samples)
        return {
            "time_ms": timestamp,
            "mix": mix,
            "left": None if mono else levels(samples[:, 0]),
            "right": None if mono else levels(samples[:, 1]),
            "spectrum": bands,
            **self.tempo.update(mix["rms"], self.elapsed, timestamp),
        }
