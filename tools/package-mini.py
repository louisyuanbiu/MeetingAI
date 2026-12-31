"""Package the clean app and independently installable, pinned components."""
import hashlib
from pathlib import Path
import sys
import tempfile
import zipfile


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def put(archive, name, data, compressed=True):
    entry = zipfile.ZipInfo(name)
    entry.create_system = 0
    if compressed:
        entry.compress_type = zipfile.ZIP_DEFLATED
    with archive.open(entry, "w") as dest:
        for offset in range(0, len(data), 1024 * 1024):
            dest.write(data[offset:offset + 1024 * 1024])


def build(app, models, llama, stage):
    output = app.parent
    main = output / 'MeetingAI-Mini-Windows-x64.zip'
    packs = {}
    for line in Path(__file__).with_name('portable-components.txt').read_text('ascii').splitlines():
        name, size, checksum = line.split()
        if name.startswith('@'):
            entries = []
            packs[name[1:]] = (int(size), checksum, entries)
        else:
            entries.append((name, int(size), checksum))

    with zipfile.ZipFile(main, 'x', zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(app.rglob('*')):
            if not path.is_file():
                continue
            relative = path.relative_to(app)
            if relative.parts[0] in ('models', 'llama', '录音记录', '词库数据') or path.suffix == '.gguf':
                raise ValueError(f"Unexpected path in clean app: {relative}")
            archive.write(path, path.relative_to(output).as_posix())

    with zipfile.ZipFile(llama) as upstream:
        for name, (length, sha, entries) in packs.items():
            if name.endswith('.gguf'):
                continue  # Distributed unmodified from the pinned upstream repository.
            pack = output / name
            engine = name == 'MeetingAI-llama.zip'
            base = pack if engine else stage / name.replace('.zip', '-base.zip')
            with zipfile.ZipFile(base, 'x') as z:
                for key, size, expected in entries:
                    group, file = key.split('/', 1)
                    data = upstream.read(file) if group == 'llama' else (models / file).read_bytes()
                    if len(data) != size or hashlib.sha256(data).hexdigest() != expected:
                        raise ValueError(f"Incorrect component: {key}")
                    if engine or key != entries[-1][0]:
                        put(z, key, data)
            if not engine:
                # Match the workflow's deterministic last entry for host-side comparison.
                pack.write_bytes(base.read_bytes())
                with zipfile.ZipFile(pack, 'a') as z:
                    put(z, entries[-1][0], data, compressed=False)
            if pack.stat().st_size != length or digest(pack) != sha:
                raise ValueError(f"Pack differs from embedded manager manifest: {pack}")

    lines = [f"{digest(main)}  {main.name}"]
    lines.extend(f"{sha}  {name}" for name, (_, sha, _) in packs.items())
    source = output / 'FFmpeg-source.tar.xz'
    lines.append(f"{digest(source)}  {source.name}")
    (output / 'SHA256SUMS.txt').write_text('\n'.join(lines) + '\n', encoding='ascii')


if __name__ == '__main__':
    app, models, llama = map(Path, sys.argv[1:4])
    if len(sys.argv) == 5:
        stage = Path(sys.argv[4])
        if stage.resolve().is_relative_to(app.resolve()):
            raise ValueError("Keep temporary files outside the app")
        stage.mkdir(parents=True, exist_ok=True)
        build(app, models, llama, stage)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            build(app, models, llama, Path(tmp))
