"""Deprecated Basic Pitch CLI.

DEPRECATION NOTICE:
Subprocess execution and secondary Python 3.11 virtual environments (.venv311)
have been replaced by the native Python 3.12 `BasicPitchOnnxEngine` in
`backend.ml.basic_pitch_onnx`.
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path


def main() -> int:
    warnings.warn(
        "_basic_pitch_cli.py is deprecated and will be removed. "
        "Use backend.ml.basic_pitch_onnx.BasicPitchOnnxEngine directly in-process.",
        DeprecationWarning,
        stacklevel=2,
    )
    if len(sys.argv) != 3:
        print("usage: _basic_pitch_cli.py <audio_path> <out_dir>", file=sys.stderr)
        return 2

    audio_path, out_dir = sys.argv[1], sys.argv[2]
    out_dir_path = Path(out_dir)
    out_dir_path.mkdir(parents=True, exist_ok=True)

    from backend.ml.basic_pitch_onnx import BasicPitchOnnxEngine

    engine = BasicPitchOnnxEngine()
    stem_name = Path(audio_path).stem
    out_midi = out_dir_path / f"{stem_name}_basic_pitch.mid"
    result = engine.transcribe(audio_path, out_midi_path=out_midi)
    return 0 if result.midi_path and result.midi_path.exists() else 1


if __name__ == "__main__":
    sys.exit(main())
