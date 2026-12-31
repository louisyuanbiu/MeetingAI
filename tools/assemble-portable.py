"""Complete the ASR and speaker ZIPs and optionally stage the separate GGUF."""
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

COMPONENTS = {
    "MeetingAI-ASR": (
        "model.int8.onnx",
        "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/resolve/2365baeacb507f821a0c8120fcee3d484dba7a07",
        "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"),
    "MeetingAI-Speakers": (
        "3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx",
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
    parser.add_argument("basedir", type=Path, help="Directory containing the two *-base.zip files")
    parser.add_argument("outputdir", type=Path)
    parser.add_argument("--models", type=Path, help="Local weights instead of Hugging Face")
    parser.add_argument("--gguf", action="store_true", help="Also stage the GGUF next to the ZIPs")
    args = parser.parse_args()
    args.outputdir.mkdir(parents=True, exist_ok=True)
    outputs = [args.outputdir / f"{key}.zip" for key in COMPONENTS]
    if args.gguf:
        outputs.append(args.outputdir / GGUF_NAME)
    for path in outputs:
        if path.exists():
            raise FileExistsError(path)
    with tempfile.TemporaryDirectory(dir=args.outputdir) as tmp:
        tmp = Path(tmp)
        for key, (name, source, sha256) in COMPONENTS.items():
            base = args.basedir / f"{key}-base.zip"
            archive = tmp / f"{key}.zip"
            if not zipfile.is_zipfile(base):
                raise ValueError(f"Missing or invalid ZIP: {base}")
            shutil.copyfile(base, archive)
            with zipfile.ZipFile(archive, "a") as package:
                names = {n.replace("\\", "/").lower() for n in package.namelist()}
                if any(n.endswith(".gguf") for n in names) or any(
                    f"models/{item[0]}" in names for item in COMPONENTS.values()
                ):
                    raise ValueError(f"Unexpected model in {base.name}")
                spec = source, sha256
                path = verified_model(name, spec, tmp, args.models)
                entry = zipfile.ZipInfo(f"models/{name}")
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
        for output in outputs:
            ready = tmp / output.name
            print(digest(ready), output.name)
            ready.rename(output)


if __name__ == "__main__":
    main()
