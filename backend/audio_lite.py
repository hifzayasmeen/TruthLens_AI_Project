"""Small numpy version of the librosa functions TruthLens uses for audio.

librosa pulls in scipy, numba, llvmlite and scikit-learn (about 300 MB), which does not fit in a
Vercel Python function next to OpenCV. analyzers.py uses librosa when it is installed and falls
back to this module otherwise. Defaults match librosa 0.11, so scores are the same either way.
Decoding uses soundfile (WAV, FLAC, OGG, MP3); formats that need FFmpeg are reported to the user.
"""
from types import SimpleNamespace
import numpy as np

N_FFT, HOP = 2048, 512


def load(path, sr=16000, duration=None):
    import soundfile as sf
    try:
        native = sf.info(path).samplerate
        frames = int(duration * native) if duration else -1
        y, native = sf.read(path, frames=frames, dtype="float32", always_2d=True)
    except Exception:
        from analyzers import InputError
        raise InputError("This audio format cannot be decoded on this server. Upload a WAV, FLAC, OGG or MP3 file.")
    y = y.mean(axis=1)
    if sr and native != sr and len(y):
        n_out = int(np.ceil(len(y) * sr / native))
        spec = np.fft.rfft(y)
        keep = n_out // 2 + 1
        spec = spec[:keep] if len(spec) >= keep else np.pad(spec, (0, keep - len(spec)))
        y = np.fft.irfft(spec, n_out) * (n_out / len(y))
    return y.astype(np.float32), (sr or native)


def _frames(y, frame_length, hop_length):
    """Centre-padded frames, shape (frame_length, n_frames), like librosa with center=True."""
    y = np.pad(np.asarray(y, dtype=np.float64), frame_length // 2)
    n = 1 + (len(y) - frame_length) // hop_length
    idx = np.arange(frame_length)[:, None] + hop_length * np.arange(n)[None, :]
    return y[idx]


def _hann(n):  # periodic Hann window (scipy get_window with fftbins=True)
    return 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(n) / n)


def stft(y, n_fft=N_FFT, hop_length=HOP):
    return np.fft.rfft(_frames(y, n_fft, hop_length) * _hann(n_fft)[:, None], axis=0)


def fft_frequencies(sr=22050, n_fft=N_FFT):
    return np.fft.rfftfreq(n_fft, 1.0 / sr)


def rms(y=None, frame_length=N_FFT, hop_length=HOP):
    return np.sqrt(np.mean(np.abs(_frames(y, frame_length, hop_length)) ** 2, axis=0))[None, :]


def _hz_to_mel(f):  # Slaney mel scale (librosa default, htk=False)
    f = np.asarray(f, dtype=np.float64); f_sp, min_log_hz = 200.0 / 3, 1000.0
    mels = f / f_sp; min_log_mel = min_log_hz / f_sp; logstep = np.log(6.4) / 27.0
    return np.where(f >= min_log_hz, min_log_mel + np.log(np.maximum(f, 1e-10) / min_log_hz) / logstep, mels)


def _mel_to_hz(m):
    m = np.asarray(m, dtype=np.float64); f_sp, min_log_hz = 200.0 / 3, 1000.0
    min_log_mel = min_log_hz / f_sp; logstep = np.log(6.4) / 27.0
    return np.where(m >= min_log_mel, min_log_hz * np.exp(logstep * (m - min_log_mel)), f_sp * m)


def _mel_filters(sr, n_fft, n_mels):
    fft_f = fft_frequencies(sr, n_fft)
    mel_f = _mel_to_hz(np.linspace(_hz_to_mel(0.0), _hz_to_mel(sr / 2.0), n_mels + 2))
    fdiff = np.diff(mel_f); ramps = np.subtract.outer(mel_f, fft_f)
    w = np.maximum(0, np.minimum(-ramps[:-2] / fdiff[:-1, None], ramps[2:] / fdiff[1:, None]))
    return w * (2.0 / (mel_f[2:n_mels + 2] - mel_f[:n_mels]))[:, None]  # Slaney area normalisation


def melspectrogram(y=None, sr=22050, n_mels=128, n_fft=N_FFT, hop_length=HOP):
    return _mel_filters(sr, n_fft, n_mels) @ (np.abs(stft(y, n_fft, hop_length)) ** 2)


def power_to_db(S, ref=1.0, amin=1e-10, top_db=80.0):
    db = 10.0 * np.log10(np.maximum(amin, S)) - 10.0 * np.log10(max(amin, ref))
    return np.maximum(db, db.max() - top_db) if top_db is not None else db


def yin(y, fmin, fmax, sr=22050, frame_length=N_FFT, trough_threshold=0.1):
    """YIN pitch tracker, same steps as librosa.yin."""
    fr = _frames(y, frame_length, frame_length // 4)
    min_p = int(np.floor(sr / fmax)); max_p = min(int(np.ceil(sr / fmin)), frame_length - 1)
    # difference function d(k) = 2 * (ACF(0) - ACF(k)) - sum of y(m)^2 for m < k, then cumulative mean normalised
    acf = np.fft.irfft(np.abs(np.fft.rfft(fr, 2 * frame_length, axis=0)) ** 2, 2 * frame_length, axis=0)[:max_p + 1]
    energy = np.cumsum(fr ** 2, axis=0)
    diff = np.zeros((max_p + 1, fr.shape[1]))
    diff[1:] = 2 * (acf[:1] - acf[1:]) - energy[:max_p]
    num = diff[min_p:max_p + 1, :]
    cmean = np.cumsum(diff[1:max_p + 1, :], axis=0) / np.arange(1, max_p + 1)[:, None]
    d = num / (cmean[min_p - 1:max_p, :] + np.finfo(np.float64).tiny)
    # parabolic interpolation around each lag
    shifts = np.zeros_like(d)
    p, c, n = d[:-2], d[1:-1], d[2:]
    aa = n + p - 2 * c; bb = (n - p) / 2
    with np.errstate(divide="ignore", invalid="ignore"):
        shifts[1:-1] = np.where(np.abs(bb) >= np.abs(aa), 0, -bb / aa)
    # first trough under the threshold, otherwise the global minimum
    pad = np.pad(d, ((1, 1), (0, 0)), mode="edge")
    trough = (d < pad[:-2]) & (d <= pad[2:])
    trough[0] = d[0] < d[1]
    below = trough & (d < trough_threshold)
    period = np.argmax(below, axis=0)
    none = ~below.any(axis=0)
    period[none] = np.argmin(d, axis=0)[none]
    period = min_p + period + np.take_along_axis(shifts, period[None, :], axis=0)[0]
    return sr / period


feature = SimpleNamespace(rms=rms, melspectrogram=melspectrogram)
