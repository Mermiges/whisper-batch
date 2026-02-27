#!/usr/bin/env python3
"""
Batch transcribe all audio files in a directory using faster-whisper on GPU.

Usage:
    python transcribe.py /path/to/audio/files
    python transcribe.py /path/to/audio/files --model large-v3
    python transcribe.py /path/to/audio/files --output /path/to/output
    python transcribe.py /path/to/audio/files --format docx --timestamps
"""

import argparse
import logging
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

# Ensure NVIDIA pip package DLLs are on PATH (cuBLAS, etc.)
_nvidia_base = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
if _nvidia_base.is_dir():
    for bin_dir in _nvidia_base.glob("*/bin"):
        os.add_dll_directory(str(bin_dir))

from faster_whisper import WhisperModel

logger = logging.getLogger(__name__)

AUDIO_EXTENSIONS = {
    ".mp3", ".wav", ".m4a", ".flac", ".ogg", ".wma", ".aac",
    ".opus", ".webm", ".mp4", ".mkv", ".avi", ".mov",
}


# ---------------------------------------------------------------------------
# Hardware detection
# ---------------------------------------------------------------------------

def detect_gpu():
    """Detect GPU and recommend device/compute_type/model.

    Returns:
        dict with keys: device, compute_type, model, gpu_name, vram_free_gb
    """
    info = {"device": "cpu", "compute_type": "int8", "model": "tiny",
            "gpu_name": "", "vram_free_gb": 0.0}

    # Try ctranslate2 first (always available with faster-whisper)
    try:
        import ctranslate2
        gpu_count = ctranslate2.get_cuda_device_count()
        if gpu_count > 0:
            info["device"] = "cuda"
    except Exception:
        pass

    # Try pynvml for detailed VRAM info
    try:
        import pynvml
        pynvml.nvmlInit()
        count = pynvml.nvmlDeviceGetCount()
        if count > 0:
            handle = pynvml.nvmlDeviceGetHandleByIndex(0)
            mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
            name = pynvml.nvmlDeviceGetName(handle)
            if isinstance(name, bytes):
                name = name.decode("utf-8")
            info["gpu_name"] = name
            info["vram_free_gb"] = round(mem.free / (1024 ** 3), 1)
            info["device"] = "cuda"
        pynvml.nvmlShutdown()
    except Exception:
        pass

    # Recommend model/compute based on VRAM
    vram = info["vram_free_gb"]
    if info["device"] == "cuda":
        if vram >= 6.0:
            info["model"] = "large-v3"
            info["compute_type"] = "float16"
        elif vram >= 3.5:
            info["model"] = "large-v3"
            info["compute_type"] = "int8"
        elif vram >= 2.0:
            info["model"] = "medium"
            info["compute_type"] = "int8"
        elif vram >= 1.0:
            info["model"] = "small"
            info["compute_type"] = "int8"
        else:
            # CUDA available but low VRAM
            info["model"] = "medium"
            info["compute_type"] = "float16"
    else:
        info["model"] = "small"
        info["compute_type"] = "int8"

    return info


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def format_timestamp(seconds: float) -> str:
    td = timedelta(seconds=seconds)
    hours = int(td.total_seconds() // 3600)
    minutes = int((td.total_seconds() % 3600) // 60)
    secs = int(td.total_seconds() % 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def format_srt_time(seconds: float) -> str:
    td = timedelta(seconds=seconds)
    hours = int(td.total_seconds() // 3600)
    minutes = int((td.total_seconds() % 3600) // 60)
    secs = td.total_seconds() % 60
    return f"{hours:02d}:{minutes:02d}:{secs:06.3f}".replace(".", ",")


# ---------------------------------------------------------------------------
# Output writers
# ---------------------------------------------------------------------------

def write_txt(segments, output_path: Path, timestamps: bool = False):
    with open(output_path, "w", encoding="utf-8") as f:
        for seg in segments:
            if timestamps:
                f.write(f"[{format_timestamp(seg['start'])}] {seg['text']}\n")
            else:
                f.write(seg["text"] + "\n")
    print(f"  Saved: {output_path}")


def write_srt(segments, output_path: Path):
    with open(output_path, "w", encoding="utf-8") as f:
        for i, seg in enumerate(segments, 1):
            s = format_srt_time(seg["start"])
            e = format_srt_time(seg["end"])
            f.write(f"{i}\n{s} --> {e}\n{seg['text']}\n\n")
    print(f"  Saved: {output_path}")


def write_docx(segments, output_path: Path, audio_name: str = "",
               timestamps: bool = True):
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.add_heading("Transcript", level=0)

    if audio_name:
        p = doc.add_paragraph()
        p.add_run("Source: ").bold = True
        p.add_run(audio_name)

    p = doc.add_paragraph()
    p.add_run("Transcribed: ").bold = True
    p.add_run(datetime.now().strftime("%B %d, %Y at %I:%M %p"))

    if segments:
        duration = segments[-1]["end"]
        p = doc.add_paragraph()
        p.add_run("Duration: ").bold = True
        p.add_run(format_timestamp(duration))

    doc.add_paragraph("")

    for seg in segments:
        p = doc.add_paragraph()
        if timestamps:
            run = p.add_run(f"[{format_timestamp(seg['start'])}] ")
            run.bold = True
            run.font.size = Pt(9)
        p.add_run(seg["text"])

    doc.save(str(output_path))
    print(f"  Saved: {output_path}")


# ---------------------------------------------------------------------------
# Core transcription
# ---------------------------------------------------------------------------

def transcribe_file(model, audio_path: Path, output_path: Path, fmt: str,
                    timestamps: bool, language: str):
    print(f"\n{'=' * 60}")
    print(f"  {audio_path.name}")
    print(f"{'=' * 60}")

    start = time.time()

    segments_raw, info = model.transcribe(
        str(audio_path),
        language=language,
        beam_size=5,
        word_timestamps=False,
        vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=500, speech_pad_ms=200),
    )

    segments = []
    for seg in segments_raw:
        segments.append({"start": seg.start, "end": seg.end, "text": seg.text.strip()})
        pct = min(100, int(seg.end / max(info.duration, 1) * 100))
        print(f"\r  [{pct:3d}%] {format_timestamp(seg.start)} {seg.text.strip()[:70]}",
              end="", flush=True)

    elapsed = time.time() - start
    ratio = elapsed / info.duration if info.duration > 0 else 0
    print(f"\n  Done: {len(segments)} segments in {elapsed:.1f}s "
          f"({ratio:.2f}x realtime)")

    # Write output
    if fmt == "txt":
        write_txt(segments, output_path, timestamps=timestamps)
    elif fmt == "srt":
        write_srt(segments, output_path)
    elif fmt == "docx":
        write_docx(segments, output_path, audio_name=audio_path.name,
                   timestamps=timestamps)
        # Also save a plain-text companion
        txt_path = output_path.with_suffix(".txt")
        write_txt(segments, txt_path, timestamps=True)

    return len(segments)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Batch transcribe audio files using faster-whisper on GPU")
    parser.add_argument("directory", help="Directory containing audio files")
    parser.add_argument("--model", default="auto",
                        choices=["auto", "tiny", "base", "small", "medium", "large-v3"],
                        help="Whisper model size (default: auto-detect from VRAM)")
    parser.add_argument("--output", "-o",
                        help="Output directory (default: same as input)")
    parser.add_argument("--format", "-f", default="txt",
                        choices=["txt", "srt", "docx"],
                        help="Output format (default: txt)")
    parser.add_argument("--language", default="en",
                        help="Language code (default: en)")
    parser.add_argument("--timestamps", "-t", action="store_true",
                        help="Include timestamps in output")
    parser.add_argument("--recursive", "-r", action="store_true",
                        help="Search subdirectories for audio files")
    parser.add_argument("--device", default="auto",
                        choices=["auto", "cuda", "cpu"],
                        help="Force device (default: auto-detect)")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    if args.verbose:
        logging.basicConfig(level=logging.DEBUG)

    input_dir = Path(args.directory)
    if not input_dir.is_dir():
        print(f"Error: Not a directory: {input_dir}")
        sys.exit(1)

    output_dir = Path(args.output) if args.output else input_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    # Find audio files
    if args.recursive:
        files = sorted(f for f in input_dir.rglob("*")
                       if f.suffix.lower() in AUDIO_EXTENSIONS)
    else:
        files = sorted(f for f in input_dir.iterdir()
                       if f.suffix.lower() in AUDIO_EXTENSIONS)

    if not files:
        print(f"No audio files found in {input_dir}")
        sys.exit(0)

    print(f"Found {len(files)} audio file(s)")

    # Hardware detection
    hw = detect_gpu()

    if args.device != "auto":
        hw["device"] = args.device
        if args.device == "cpu":
            hw["compute_type"] = "int8"

    if args.model != "auto":
        hw["model"] = args.model

    model_size = hw["model"]
    device = hw["device"]
    compute_type = hw["compute_type"]

    print(f"Model:   {model_size}")
    gpu_label = hw["gpu_name"] or "CPU"
    vram_info = f", {hw['vram_free_gb']}GB free" if hw["vram_free_gb"] else ""
    print(f"Device:  {device} ({gpu_label}{vram_info})")
    print(f"Compute: {compute_type}")
    print(f"Output:  {output_dir} ({args.format})")

    # Load model once
    print(f"\nLoading {model_size} model...")
    t0 = time.time()
    model = WhisperModel(model_size, device=device, compute_type=compute_type)
    print(f"Model loaded in {time.time() - t0:.1f}s")

    # Transcribe all files
    total_start = time.time()
    total_segments = 0

    for audio_file in files:
        ext_map = {"txt": ".txt", "srt": ".srt", "docx": ".docx"}
        out_file = output_dir / (audio_file.stem + ext_map[args.format])
        total_segments += transcribe_file(
            model, audio_file, out_file, args.format,
            args.timestamps, args.language)

    total_elapsed = time.time() - total_start
    print(f"\n{'=' * 60}")
    print(f"  All done: {len(files)} file(s), {total_segments} segments, "
          f"{total_elapsed:.1f}s total")
    print(f"{'=' * 60}")


if __name__ == "__main__":
    main()
