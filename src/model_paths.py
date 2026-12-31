"""Keep the Windows sherpa-onnx native file API independent of the install path."""
from pathlib import Path


def native_path(path):
    # The CLI workers run from the application root. Some sherpa-onnx
    # components cannot open a UTF-8 absolute path on Windows.
    cwd = Path.cwd()
    return str(path.relative_to(cwd) if path.is_relative_to(cwd) else path)
