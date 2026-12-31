"""Build the Lite ZIP and optionally stage the separate local summary model."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile


GGUF_NAME = "Qwen3-1.7B-Q4_K_M.gguf"
GGUF_MODEL = (
    "unsloth/Qwen3-1.7B-GGUF/resolve/d7f544eead698dbd1f15126ef60b45a1e1933222",
    "b139949c5bd74937ad8ed8c8cf3d9ffb1e99c866c823204dc42c0d91fa181897")

MODELS = {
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


def verified_model(name, spec, tmp, local):
    source, sha256 = spec
    path = (local if local is not None else tmp) / name
    if local is None:
        subprocess.run(["curl", "-fsSL", "--retry", "4", "--max-time", "600",
                        "-o", str(path), f"https://huggingface.co/{source}/{name}"], check=True)
    if digest(path) != sha256:
        raise ValueError(f"Unexpected digest for {name}")
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runtime", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--stage-from", type=Path, help="Create the runtime ZIP from a clean packaged MeetingAI directory")
    parser.add_argument("--models", type=Path, help="Local weights instead of Hugging Face")
    parser.add_argument("--gguf", action="store_true", help="Also stage the GGUF next to the ZIP")
    args = parser.parse_args()
    gguf = args.output.with_name(GGUF_NAME)
    if args.output.exists():
        raise FileExistsError(args.output)
    if args.gguf and (gguf.exists() or args.output == gguf):
        raise FileExistsError(gguf)
    if args.stage_from:
        source = args.stage_from.resolve()
        excluded = {source / "models" / name for name in MODELS}
        with zipfile.ZipFile(args.runtime, "x", zipfile.ZIP_DEFLATED) as core:
            for path in sorted(source.rglob("*")):
                if path.is_file() and path not in excluded:
                    core.write(path, path.relative_to(source.parent).as_posix())
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        tmp = Path(tmp)
        archive = tmp / "portable.zip"
        shutil.copyfile(args.runtime, archive)
        with zipfile.ZipFile(archive, "a") as package:
            if "MeetingAI/MeetingAI.exe" not in package.namelist():
                raise ValueError("Missing launcher")
            if any(name.lower().endswith(".gguf") for name in package.namelist()):
                raise ValueError("Lite runtime must not contain a GGUF model")
            for name, spec in MODELS.items():
                path = verified_model(name, spec, tmp, args.models)
                entry = zipfile.ZipInfo(f"MeetingAI/models/{name}")
                if entry.filename in package.namelist():
                    raise ValueError(f"Duplicate model {name}")
                # Quantized weights are already compact. Store unchanged so the
                # locally tested and hosted archives have identical bytes.
                entry.create_system = 0
                entry.compress_type = zipfile.ZIP_STORED
                with path.open("rb") as src, package.open(entry, "w") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
        if archive.stat().st_size >= 2**31:
            raise ValueError("Release file too large")
        if args.gguf:
            model = verified_model(GGUF_NAME, GGUF_MODEL, tmp, args.models)
            if args.models is not None:
                shutil.copyfile(model, tmp / GGUF_NAME)
            (tmp / GGUF_NAME).rename(gguf)
            print(GGUF_MODEL[1], gguf.name)
        print(digest(archive), args.output.name)
        archive.rename(args.output)


if __name__ == "__main__":
    main()
