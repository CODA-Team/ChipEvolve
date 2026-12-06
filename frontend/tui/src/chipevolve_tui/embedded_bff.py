"""Run the repository's BFF on loopback for the duration of the TUI."""

from __future__ import annotations

import importlib.util
import secrets
from http.server import ThreadingHTTPServer
from importlib.machinery import SourceFileLoader
from pathlib import Path
from threading import Thread
from types import ModuleType


class _ReadOnlyLoader(SourceFileLoader):
    def set_data(self, path: str, data: bytes, **kwargs: object) -> None:
        """Skip writing bytecode alongside the backend source."""


def _load_bff(script: Path) -> ModuleType:
    loader = _ReadOnlyLoader("_chipevolve_embedded_bff", str(script))
    spec = importlib.util.spec_from_file_location(loader.name, script, loader=loader)
    if spec is None:
        raise ImportError(f"Cannot load frontend BFF from {script}")
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _find_bff() -> Path:
    relative_path = Path("admin/release/frontend_api.py")
    for origin in (Path(__file__).resolve().parent, Path.cwd()):
        for parent in (origin, *origin.parents):
            if (script := parent / relative_path).is_file():
                return script
    raise FileNotFoundError(
        "Cannot find admin/release/frontend_api.py in the ChipEvolve checkout"
    )


class EmbeddedBff:
    def __init__(self, config_path: Path, *, bff_script: Path | None = None) -> None:
        self.config_path = config_path
        self.bff_script = bff_script
        self.base_url: str
        self.token: str
        self._server: ThreadingHTTPServer
        self._thread: Thread

    def __enter__(self) -> EmbeddedBff:
        bff = _load_bff(self.bff_script or _find_bff())
        self.token = secrets.token_urlsafe(32)
        self._server = bff.create_server(
            self.config_path, host="127.0.0.1", port=0, token=self.token
        )
        self.base_url = f"http://127.0.0.1:{self._server.server_port}"
        self._thread = Thread(
            target=self._server.serve_forever,
            kwargs={"poll_interval": 0.1},
            name="chipevolve-bff",
            daemon=True,
        )
        try:
            self._thread.start()
        except RuntimeError:
            self._server.server_close()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        try:
            self._server.shutdown()
        finally:
            self._server.server_close()
            self._thread.join()
