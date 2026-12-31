"""Append verified weights to a prebuilt Windows runtime ZIP, locally or in CI."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile


MODELS = {
    "Qwen3-1.7B-Q4_K_M.gguf": (
        "unsloth/Qwen3-1.7B-GGUF/resolve/d7f544eead698dbd1f15126ef60b45a1e1933222",
        "b139949c5bd74937ad8ed8c8cf3d9ffb1e99c866c823204dc42c0d91fa181897"),
    "model.int8.onnx": (
        "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/2365baeacb507f821a0c8120fcee3d484dba7a07",
        "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"),
    "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx": (
        "csukuangfj/speaker-embedding-models/resolve/7829dca2f727a909e19d85983779c16db91a8f98",
        "f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498"),
}


def digest(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--models", type=Path, help="Local weights instead of Hugging Face")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        archive = Path(tmp) / "portable.zip"
        shutil.copyfile(args.runtime, archive)
        with zipfile.ZipFile(archive, "a") as package:
            if "MeetingAI/MeetingAI.exe" not in package.namelist():
                raise ValueError("Missing launcher")
            for name, (source, sha256) in MODELS.items():
                path = (args.models or Path(tmp)) / name
                if not args.models:
                    subprocess.run(["curl", "-fsSL", "--retry", "4", "--max-time", "600",
                                    "-o", str(path), f"https://huggingface.co/{source}/{name}"], check=True)
                if digest(path) != sha256:
                    raise ValueError(f"Unexpected digest for {name}")
                entry = zipfile.ZipInfo(f"MeetingAI/models/{name}")
                if entry.filename in package.namelist():
                    raise ValueError(f"Duplicate model {name}")
                # Quantized weights are already compact. Store unchanged so the
                # locally tested and hosted archives have identical bytes.
                entry.create_system = 0
                with path.open("rb") as src, package.open(entry, "w") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
        if archive.stat().st_size >= 2**31:
            raise ValueError("Release file too large")
        print(digest(archive), args.output.name)
        if args.output.exists():
            raise FileExistsError(args.output)
        archive.rename(args.output)


if __name__ == "__main__":
    main()
